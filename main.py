@app.post("/api/set-status")
def set_status(item_id: int = Form(...), status: str = Form(...), pin: str = Form("")):
    if ADMIN_PIN and pin != ADMIN_PIN:
        raise HTTPException(status_code=403, detail="Invalid Admin PIN")

    clean_status = status.strip().lower()
    db_val = "Owned" if clean_status == "owned" else ("Wishlist" if clean_status == "wishlist" else "")
    turso_query("UPDATE catalog_items SET status = ? WHERE id = ?;", [db_val, item_id])

    existing_copy = turso_query("SELECT id FROM user_copies WHERE catalog_item_id = ? LIMIT 1;", [item_id])
    if existing_copy:
        turso_query("UPDATE user_copies SET status = ? WHERE catalog_item_id = ?;", [db_val, item_id])
    else:
        turso_query(
            "INSERT INTO user_copies (catalog_item_id, status, format_edition, isbn_upc, consumed, condition_notes) "
            "VALUES (?, ?, 'Paperback', '', 0, '');",
            [item_id, db_val],
        )
    return {"ok": True, "id": item_id, "status": clean_status}


@app.post("/api/scan-barcode")
def scan_barcode(code: str = Form(...), target_status: str = Form("owned"), pin: str = Form("")):
    if ADMIN_PIN and pin != ADMIN_PIN:
        raise HTTPException(status_code=403, detail="Invalid Admin PIN")

    clean_code = code.strip().replace("-", "")
    if not clean_code:
        raise HTTPException(status_code=400, detail="Empty barcode")

    matches = turso_query(
        "SELECT * FROM catalog_items WHERE REPLACE(COALESCE(isbn, ''), '-', '') = ? LIMIT 1;",
        [clean_code],
    )
    if not matches:
        copy_matches = turso_query(
            "SELECT catalog_item_id FROM user_copies WHERE REPLACE(COALESCE(isbn_upc, ''), '-', '') = ? LIMIT 1;",
            [clean_code],
        )
        if copy_matches:
            matches = turso_query("SELECT * FROM catalog_items WHERE id = ? LIMIT 1;", [copy_matches[0]["catalog_item_id"]])

    db_val = "Owned" if target_status == "owned" else "Wishlist"

    if matches:
        book = normalize_book(matches[0])
        turso_query("UPDATE catalog_items SET status = ?, isbn = ? WHERE id = ?;", [db_val, clean_code, book["id"]])
        existing_copy = turso_query("SELECT id FROM user_copies WHERE catalog_item_id = ? LIMIT 1;", [book["id"]])
        if existing_copy:
            turso_query("UPDATE user_copies SET status = ?, isbn_upc = ? WHERE catalog_item_id = ?;", [db_val, clean_code, book["id"]])
        else:
            turso_query(
                "INSERT INTO user_copies (catalog_item_id, status, format_edition, isbn_upc, consumed, condition_notes) "
                "VALUES (?, ?, 'Paperback', ?, 0, '');",
                [book["id"], db_val, clean_code],
            )
        book["status"] = target_status
        book["isbn"] = clean_code
        return {"ok": True, "action": "updated", "book": book}

    turso_query(
        "INSERT INTO catalog_items (media_type, title, isbn, status) VALUES ('Book - Fiction', ?, ?, ?);",
        [f"Scanned Star Trek Book ({clean_code})", clean_code, db_val],
    )
    created = turso_query(
        "SELECT * FROM catalog_items WHERE REPLACE(COALESCE(isbn, ''), '-', '') = ? ORDER BY id DESC LIMIT 1;",
        [clean_code],
    )
    new_book = normalize_book(created[0])
    turso_query(
        "INSERT INTO user_copies (catalog_item_id, status, format_edition, isbn_upc, consumed, condition_notes) "
        "VALUES (?, ?, 'Paperback', ?, 0, '');",
        [new_book["id"], db_val, clean_code],
    )
    return {"ok": True, "action": "created", "book": new_book}