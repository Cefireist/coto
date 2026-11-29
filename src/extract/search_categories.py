def get_level_one_categories(session, categories_url, make_request):
    """
    Download Coto's category tree and return its main subcategories
    (Level 1), excluding the "Ofertas" section and deduplicating IDs.
    """
    data = make_request(session, categories_url, params={})
    if not isinstance(data, dict) or not data:
        raise RuntimeError("Could not download Coto's category tree.")

    categories = []
    seen_ids = set()

    output = data.get("output") or []
    if not isinstance(output, list):
        raise RuntimeError("Invalid category tree format: 'output' is not a list.")

    for block in output:
        if not isinstance(block, dict):
            continue
        top = block.get("topLevelCategory") or {}
        if not isinstance(top, dict):
            continue
        top_id = str(top.get("categoryId", ""))
        top_name = top.get("displayName", "")

        # Ignore "Ofertas" because it is a filter rather than a physical department.
        if not top_id.startswith("catv"):
            continue

        subcategories = top.get("subCategories") or []
        if not isinstance(subcategories, list):
            continue

        for subcategory in subcategories:
            if not isinstance(subcategory, dict):
                continue
            category_id = str(subcategory.get("categoryId", ""))
            if category_id.startswith("catv") and category_id not in seen_ids:
                seen_ids.add(category_id)
                categories.append({
                    "department": top_name,
                    "subcategory": subcategory.get("displayName", ""),
                    "category_id": category_id,
                    "web_url": f"https://www.cotodigital.com.ar/sitios/cdigi/{subcategory.get('navigationState', '')}"
                })

    if not categories:
        raise RuntimeError("No valid 'catv' categories were found in Coto's category tree.")

    return categories


CATEGORIES_URL = "https://www.coto.com.ar/rest/model/atg/actors/cBackOfficeActor/constructorCategories?pushSite=CotoDigital&_dynSessConf=-4248237959111523937"


def main():
    if __package__:
        from .coto_api_scraper import create_robust_session, make_safe_request
    else:
        from coto_api_scraper import create_robust_session, make_safe_request

    session = create_robust_session()
    try:
        categories = get_level_one_categories(
            session, CATEGORIES_URL, make_safe_request
        )
    finally:
        session.close()
    print(categories)


if __name__ == "__main__":
    main()