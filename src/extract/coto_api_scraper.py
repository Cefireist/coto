import os
import re
import math
import time
import logging
import requests
import pandas as pd
from datetime import datetime
from pathlib import Path
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Configure logs to show warnings and errors with exact timestamps.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)

def create_robust_session(http_retries=3, backoff_factor=1.5):
    """
    Create an HTTP session that reuses connections and retries network errors
    and server load-related status codes (429, 5xx).
    """
    session = requests.Session()
    session.headers.update({
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36',
        'Accept': 'application/json'
    })

    retry_strategy = Retry(
        total=http_retries,
        backoff_factor=backoff_factor,  # Delays: 1.5s, 3s, 6s...
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        raise_on_status=False
    )

    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session

def make_safe_request(session, url, params, max_app_attempts=3, timeout=20):
    """
    Send a GET request and validate the HTTP status and JSON response.
    Retry if the server returns non-JSON content or the request times out.
    """
    for attempt in range(1, max_app_attempts + 1):
        try:
            response = session.get(url, params=params, timeout=timeout)
            response.raise_for_status()
            return response.json()
        except (requests.exceptions.RequestException, ValueError) as error:
            # ValueError also covers requests.exceptions.JSONDecodeError.
            if attempt == max_app_attempts:
                logging.error(
                    f"Request failed after {max_app_attempts} attempts with params {params}: {error}"
                )
                return None
            wait_seconds = 2 ** attempt
            logging.warning(
                f"Attempt {attempt}/{max_app_attempts} failed ({error}). "
                f"Retrying in {wait_seconds}s..."
            )
            time.sleep(wait_seconds)
    return None

def extract_category_id_from_url(web_url):
    """Extract the category code (e.g. catv00003539) from the browser URL."""
    match = re.search(r'(catv\d+)', web_url)
    if not match:
        raise ValueError(f"No valid 'catv' category code was found in URL: {web_url}")
    return match.group(1)

def scrape_category_raw(web_url, capture_time=None, delay_seconds=0.5, session=None):
    category_id = extract_category_id_from_url(web_url)
    api_url = f"https://api.coto.com.ar/api/v1/ms-digital-sitio-bff-web/api/v1/products/categories/{category_id}"

    if capture_time is None:
        capture_time = datetime.now().astimezone()

    close_session_at_end = False
    if session is None:
        session = create_robust_session()
        close_session_at_end = True

    products_per_page = 24
    params = {
        'page': 1,
        'key': 'key_r6xzz4IAoTWcipni',
        'num_results_per_page': products_per_page,
        'pre_filter_expression': '{"name":"store_availability","value":"200"}'
    }

    capture_date = capture_time.strftime("%Y-%m-%d")
    capture_timestamp = capture_time.isoformat(timespec="seconds")
    raw_records = []
    current_page = 1
    total_pages = 1
    total_products = 0

    logging.info(f"Starting extraction for category: {category_id}")

    try:
        while current_page <= total_pages:
            params['page'] = current_page
            logging.info(f"  -> Downloading page {current_page} of {total_pages}...")

            response_json = make_safe_request(session, api_url, params)

            if not isinstance(response_json, dict) or not response_json:
                raise RuntimeError(
                    f"Could not retrieve a valid JSON object on page {current_page} "
                    f"for category {category_id}; the category will not be saved."
                )

            response_data = response_json.get('response')
            if not isinstance(response_data, dict):
                raise RuntimeError(
                    f"Invalid 'response' payload on page {current_page} for category "
                    f"{category_id}; the category will not be saved."
                )

            reported_total = response_data.get('total_num_results', total_products)
            if current_page == 1:
                total_products = reported_total
                total_pages = max(1, math.ceil(total_products / products_per_page))
                logging.info(
                    f"  Total reported by Coto: {total_products} products "
                    f"({total_pages} pages)."
                )
            elif reported_total != total_products:
                logging.warning(
                    f"  Total reported by Coto changed mid-scrape for {category_id}: "
                    f"{total_products} -> {reported_total}."
                )
                total_products = reported_total
                total_pages = max(1, math.ceil(total_products / products_per_page))

            results = response_data.get('results', [])
            if not isinstance(results, list):
                raise RuntimeError(
                    f"Page {current_page} for category {category_id} returned "
                    "an invalid 'results' payload; the category will not be saved."
                )

            expected_results = min(
                products_per_page,
                max(0, total_products - (current_page - 1) * products_per_page),
            )
            if len(results) != expected_results:
                if expected_results > 0 and len(results) == 0:
                    raise RuntimeError(
                        f"Page {current_page} for category {category_id} returned "
                        f"0 products; expected {expected_results}. "
                        "The category will not be saved."
                    )
                if current_page < total_pages:
                    raise RuntimeError(
                        f"Page {current_page} for category {category_id} returned "
                        f"{len(results)} products; expected {expected_results}. "
                        "The category will not be saved."
                    )
                logging.warning(
                    f"Final page {current_page} for category {category_id} returned "
                    f"{len(results)} products; expected {expected_results}. "
                    "Saving available products."
                )

            for item_index, item in enumerate(results):
                if not isinstance(item, dict) or not isinstance(item.get('data'), dict):
                    logging.warning(
                        f"Skipping invalid product entry at index {item_index} "
                        f"on page {current_page} for category {category_id}."
                    )
                    continue
                raw_row = item['data'].copy()
                raw_row['_capture_date'] = capture_date
                raw_row['_capture_timestamp'] = capture_timestamp
                raw_row['_queried_category_id'] = category_id
                raw_records.append(raw_row)

            current_page += 1
            if current_page <= total_pages:
                time.sleep(delay_seconds)
    finally:
        if close_session_at_end:
            session.close()

    return pd.DataFrame(raw_records)

def upload_parquet_to_b2(catalog_df, output_path):
    required_settings = {
        "B2_KEY_ID": os.getenv("B2_KEY_ID"),
        "B2_APPLICATION_KEY": os.getenv("B2_APPLICATION_KEY"),
        "B2_ENDPOINT_URL": os.getenv("B2_ENDPOINT_URL"),
        "B2_BUCKET_NAME": os.getenv("B2_BUCKET_NAME"),
    }
    missing_settings = [
        name for name, value in required_settings.items() if not value
    ]

    if missing_settings:
        if os.getenv("GITHUB_ACTIONS") == "true":
            raise RuntimeError(
                "Missing Backblaze configuration: "
                + ", ".join(missing_settings)
            )
        logging.warning(
            "Backblaze upload skipped; missing configuration: %s",
            ", ".join(missing_settings),
        )
        return

    storage_opts = {
        "key": os.environ["B2_KEY_ID"],
        "secret": os.environ["B2_APPLICATION_KEY"],
        "client_kwargs": {"endpoint_url": os.environ["B2_ENDPOINT_URL"]},
    }
    bucket_name = os.environ["B2_BUCKET_NAME"]
    b2_path = f"s3://{bucket_name}/raw_db/{output_path.name}"
    catalog_df.to_parquet(b2_path, index=False, storage_options=storage_opts, compression="zstd")
    logging.info("Parquet uploaded to Backblaze B2: %s", b2_path)


def write_github_step_summary(
    successful_categories,
    empty_categories,
    failed_category_details,
    total_rows,
    unique_skus,
    output_path=None,
):
    """Write a run summary to GitHub Actions Step Summary when available."""
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return

    status = (
        "Partial success (some categories failed)"
        if failed_category_details
        else "Success"
    )
    lines = [
        f"### Daily Coto Scraper: {status}",
        "",
        f"- **Successful categories:** {successful_categories}",
        f"- **Empty categories:** {empty_categories}",
        f"- **Failed categories:** {len(failed_category_details)}",
        f"- **Saved observations:** {total_rows}",
        f"- **Unique SKUs:** {unique_skus}",
        f"- **Output file:** `{output_path.name if output_path else 'None'}`",
    ]
    if failed_category_details:
        lines.extend(["", "#### Failed Categories"])
        lines.extend(f"- {detail}" for detail in failed_category_details)

    with open(summary_path, "a", encoding="utf-8") as summary_file:
        summary_file.write("\n".join(lines) + "\n")


def main():
    if __package__:
        from .search_categories import CATEGORIES_URL, get_level_one_categories
    else:
        from search_categories import CATEGORIES_URL, get_level_one_categories

    capture_time = datetime.now().astimezone()
    filename_timestamp = capture_time.strftime("%Y%m%d_%H%M%S")
    output_directory = Path(__file__).resolve().parents[2] / "raw_db"
    output_directory.mkdir(parents=True, exist_ok=True)

    session = create_robust_session()
    try:
        categories = get_level_one_categories(
            session, CATEGORIES_URL, make_safe_request
        )
        max_categories = os.getenv("MAX_CATEGORIES", "").strip()
        if max_categories:
            try:
                max_categories = int(max_categories)
            except ValueError as error:
                raise ValueError("MAX_CATEGORIES must be a positive integer.") from error
            if max_categories < 1:
                raise ValueError("MAX_CATEGORIES must be a positive integer.")
            categories = categories[:max_categories]
            logging.info("Limiting extraction to %s categories.", len(categories))

        logging.info(f"Found {len(categories)} categories. Starting product extraction.")

        successful_categories = 0
        failed_category_details = []
        empty_categories = 0
        category_dataframes = []
        for index, category in enumerate(categories):
            if index > 0:
                time.sleep(0.5)

            category_id = category["category_id"]
            category_name = category["subcategory"]
            department_name = category["department"]
            logging.info(
                f"Category {index + 1}/{len(categories)}: "
                f"{department_name} > {category_name} ({category_id})"
            )

            category_df = None
            max_category_attempts = 2
            for attempt in range(1, max_category_attempts + 1):
                try:
                    category_df = scrape_category_raw(
                        category["web_url"],
                        capture_time,
                        delay_seconds=0.5,
                        session=session,
                    )
                    break
                except Exception as error:
                    if attempt == max_category_attempts:
                        detail = f"{department_name} > {category_name} ({category_id}): {error}"
                        failed_category_details.append(detail)
                        logging.error("Category failed permanently: %s", detail)
                        category_df = None
                    else:
                        logging.warning(
                            "Category %s failed on attempt %s/%s (%s). Retrying in 5s...",
                            category_id,
                            attempt,
                            max_category_attempts,
                            error,
                        )
                        time.sleep(5)

            if category_df is None:
                continue

            if category_df.empty:
                empty_categories += 1
                logging.warning(
                    f"No products returned for {category_name} ({category_id}); "
                    "no file will be created."
                )
                continue

            category_dataframes.append(category_df)
            successful_categories += 1
            logging.info(
                f"Retrieved {len(category_df)} products for {category_name} "
                f"({category_id})."
            )
    finally:
        session.close()

    if not category_dataframes:
        write_github_step_summary(
            successful_categories,
            empty_categories,
            failed_category_details,
            total_rows=0,
            unique_skus=0,
        )
        raise RuntimeError("No products were extracted. The Parquet file will not be created.")

    catalog_df = pd.concat(category_dataframes, ignore_index=True)
    if "sku_id" not in catalog_df.columns:
        raise ValueError("The extracted data does not contain the required 'sku_id' column.")

    object_columns = catalog_df.select_dtypes(include=["object"]).columns
    catalog_df[object_columns] = catalog_df[object_columns].astype("string")

    output_path = output_directory / f"coto_raw_catalog_{filename_timestamp}.parquet"
    catalog_df.to_parquet(output_path, index=False, compression="zstd")
    upload_parquet_to_b2(catalog_df, output_path)

    unique_skus = catalog_df["sku_id"].nunique()
    write_github_step_summary(
        successful_categories,
        empty_categories,
        failed_category_details,
        total_rows=len(catalog_df),
        unique_skus=unique_skus,
        output_path=output_path,
    )

    logging.info(
        f"Extraction finished: {successful_categories} categories with products, "
        f"{empty_categories} categories were empty, "
        f"{len(failed_category_details)} categories failed, "
        f"{len(catalog_df)} product-category observations saved to {output_path} "
        f"({unique_skus} unique SKUs)."
    )

    if failed_category_details:
        raise RuntimeError(
            f"{len(failed_category_details)} categories failed, but the partial "
            f"Parquet file was saved and uploaded ({output_path.name}): "
            + "; ".join(failed_category_details)
        )


if __name__ == "__main__":
    main()
