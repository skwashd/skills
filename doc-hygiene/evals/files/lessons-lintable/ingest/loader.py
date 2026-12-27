import structlog

log = structlog.get_logger()


def load(rows, supplier_id):
    """Validate feed rows and return the ones to write, with a count of the skipped."""
    logger = log.bind(supplier_id=supplier_id)
    kept, skipped = [], 0
    for row in rows:
        print("row", row)
        if not row.get("sku") or row.get("price_cents") is None:
            skipped += 1
            continue
        kept.append(row)
    logger.info("feed_loaded", kept=len(kept), skipped=skipped)
    return kept, skipped
