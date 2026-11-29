#!/usr/bin/env python3
"""
ANIME LOG. 手動覆寫表套用工具 (overrides.json)
可單獨執行（套用到所有 data-*.json），也可被其他資料腳本匯入使用，
確保已手動修正的封面、台灣譯名、分類或來源網址不會被自動化腳本覆蓋。
"""

import glob
import json
import os

ALLOWED_FIELDS = (
    "titleZh",
    "titleJp",
    "titleEn",
    "coverUrl",
    "genres",
    "sourceUrl",
    "weekday",
    "weekdayNote",
)


def load_overrides(path: str = "overrides.json") -> dict:
    """讀取 overrides.json，回傳 {anime_id: {field: value}}（自動略過 _ 開頭鍵名）。"""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fp:
            raw = json.load(fp)
    except Exception as exc:
        print(f"[警告] 讀取 {path} 失敗：{exc}")
        return {}

    items_raw = raw.get("items") if isinstance(raw, dict) and "items" in raw else raw
    if not isinstance(items_raw, dict):
        return {}

    cleaned = {}
    for anime_id, patch in items_raw.items():
        if not isinstance(anime_id, str) or anime_id.startswith("_"):
            continue
        if not isinstance(patch, dict):
            continue
        filtered = {
            k: v
            for k, v in patch.items()
            if k in ALLOWED_FIELDS and v is not None
        }
        if filtered:
            cleaned[anime_id] = filtered
    return cleaned


def is_field_locked(overrides: dict, anime_id: str, field: str) -> bool:
    patch = overrides.get(anime_id)
    return bool(patch and field in patch)


def apply_overrides_to_items(items: list, overrides: dict) -> int:
    """將 overrides 套用到作品列表（原地修改），回傳有變更的作品筆數。"""
    if not overrides:
        return 0
    changed_count = 0
    for item in items:
        anime_id = item.get("id")
        if not anime_id or anime_id not in overrides:
            continue
        patch = overrides[anime_id]
        item_changed = False
        for field, value in patch.items():
            if item.get(field) != value:
                item[field] = value
                item_changed = True
        if item_changed:
            changed_count += 1
    return changed_count


def apply_overrides_to_all_files(overrides_path: str = "overrides.json") -> int:
    overrides = load_overrides(overrides_path)
    if not overrides:
        print("overrides.json 目前無有效覆寫項目，略過。")
        return 0

    total_changed = 0
    for filepath in sorted(glob.glob("data-*.json"), reverse=True):
        with open(filepath, "r", encoding="utf-8") as fp:
            items = json.load(fp)
        changed = apply_overrides_to_items(items, overrides)
        if changed > 0:
            with open(filepath, "w", encoding="utf-8") as fp:
                json.dump(items, fp, ensure_ascii=False, indent=2)
            print(f"[overrides] {filepath} 已套用 {changed} 筆手動校正。")
            total_changed += changed
    print(f"=== overrides.json 套用完成：共更新 {total_changed} 筆 ===")
    return total_changed


if __name__ == "__main__":
    apply_overrides_to_all_files()
