#!/usr/bin/env python3
"""
ANIME LOG. 台灣正式譯名比對與批次校正腳本 (v1.0)
透過作品的日文原名 (titleJp) 查詢日文維基百科 langlinks → 中文維基百科 zh-tw 地區詞轉換 (NoteTA)，
以及 Wikidata zh-tw 標籤作為備援，產出差異報告 reports/tw-title-diff.md，
並可選擇自動套用安全項目與 overrides.json 手動校正表。
"""

import argparse
import datetime
import difflib
import glob
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from apply_overrides import (
    apply_overrides_to_all_files,
    apply_overrides_to_items,
    is_field_locked,
    load_overrides,
)

JA_WIKI_API = "https://ja.wikipedia.org/w/api.php"
ZH_WIKI_API = "https://zh.wikipedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
USER_AGENT = "AnimeLogTWTitleChecker/1.0 (+https://oezszero-one.github.io/)"

SEQUEL_RE = re.compile(
    r"(第\s*[0-9一二三四五六七八九十]+\s*[期季部章]|"
    r"Season\s*\d+|\d+(?:st|nd|rd|th)\s*Season|FINAL\s*SEASON|"
    r"Part\s*\d+|Cour\s*\d+|續篇|続編|後編|前編|最終章|完結篇|"
    r"\b(?:II|III|IV)\b|Ⅱ|Ⅲ|Ⅳ|[\s　][2-9]$)",
    re.IGNORECASE,
)

WIKI_DISAMBIG_RE = re.compile(
    r"\s*[（(][^）)]*(?:動畫|动画|漫畫|漫画|輕小說|轻小说|小說|小说|遊戲|游戏|作品|電視動畫|电视动画|日本|OVA|電影|电影)[^）)]*[）)]\s*$"
)


def normalize_key(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "").lower()
    s = re.sub(r"[\s\-_~～〜!！?？。、,.・:：;；「」『』()（）\[\]【】《》\"'♥★☆♪#×✕x]+", "", s)
    return s


def has_sequel_marker(text: str) -> bool:
    return bool(SEQUEL_RE.search(text or ""))


def clean_wiki_title(title: str) -> str:
    s = (title or "").strip()
    s = WIKI_DISAMBIG_RE.sub("", s).strip()
    if s.startswith("《") and s.endswith("》") and len(s) > 2:
        s = s[1:-1].strip()
    return s


def http_json(url: str, params: dict, timeout: int = 18) -> dict:
    qs = urllib.parse.urlencode(params)
    req = urllib.request.Request(
        f"{url}?{qs}",
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def lookup_zh_wiki_page_from_ja(title_jp: str) -> str:
    """以日文原名查 ja.wikipedia.org 的中文跨語言連結。"""
    if not title_jp:
        return ""
    try:
        res = http_json(
            JA_WIKI_API,
            {
                "action": "query",
                "format": "json",
                "redirects": 1,
                "prop": "langlinks",
                "lllang": "zh",
                "lllimit": 5,
                "titles": title_jp,
            },
        )
        pages = (res.get("query") or {}).get("pages") or {}
        for page_id, page in pages.items():
            if str(page_id) == "-1":
                continue
            links = page.get("langlinks") or []
            if links:
                return (links[0].get("*") or "").strip()
    except Exception:
        pass
    return ""


def fetch_zh_tw_variant_title(zh_page_title: str) -> str:
    """透過 zh.wikipedia.org 的 inprop=varianttitles 取得台灣慣用詞標題 (zh-tw)。"""
    if not zh_page_title:
        return ""
    try:
        res = http_json(
            ZH_WIKI_API,
            {
                "action": "query",
                "format": "json",
                "redirects": 1,
                "prop": "info",
                "inprop": "varianttitles",
                "titles": zh_page_title,
            },
        )
        pages = (res.get("query") or {}).get("pages") or {}
        for page_id, page in pages.items():
            if str(page_id) == "-1":
                continue
            variants = page.get("varianttitles") or {}
            tw = variants.get("zh-tw") or variants.get("zh-hant") or page.get("title") or ""
            return clean_wiki_title(tw)
    except Exception:
        pass
    return ""


def lookup_wikidata_tw_title(title_jp: str) -> str:
    """備援：用日文原名查 Wikidata，僅在日文標籤高度吻合時取 zh-tw 標籤或 zhwiki 條目。"""
    if not title_jp:
        return ""
    target_norm = normalize_key(title_jp)
    if len(target_norm) < 2:
        return ""
    try:
        search = http_json(
            WIKIDATA_API,
            {
                "action": "wbsearchentities",
                "format": "json",
                "language": "ja",
                "limit": 3,
                "search": title_jp,
            },
        )
        candidates = search.get("search") or []
        best_qid = ""
        for cand in candidates:
            label_norm = normalize_key(cand.get("label") or "")
            if label_norm == target_norm:
                best_qid = cand.get("id") or ""
                break
            ratio = difflib.SequenceMatcher(None, target_norm, label_norm).ratio()
            if ratio >= 0.88:
                best_qid = cand.get("id") or ""
                break
        if not best_qid:
            return ""

        ent_res = http_json(
            WIKIDATA_API,
            {
                "action": "wbgetentities",
                "format": "json",
                "ids": best_qid,
                "props": "labels|sitelinks",
                "languages": "zh-tw|zh-hant",
                "sitefilter": "zhwiki",
            },
        )
        entity = (ent_res.get("entities") or {}).get(best_qid) or {}
        zhwiki_title = ((entity.get("sitelinks") or {}).get("zhwiki") or {}).get("title") or ""
        if zhwiki_title:
            tw = fetch_zh_tw_variant_title(zhwiki_title)
            if tw:
                return tw
        labels = entity.get("labels") or {}
        tw_label = (labels.get("zh-tw") or {}).get("value") or ""
        return clean_wiki_title(tw_label)
    except Exception:
        return ""


def resolve_tw_title(title_jp: str, cache: dict) -> tuple:
    """回傳 (tw_title, source_tag)，內建快取避免重複查詢相同日文原名。"""
    key = (title_jp or "").strip()
    if not key:
        return "", ""
    if key in cache:
        return cache[key]

    zh_page = lookup_zh_wiki_page_from_ja(key)
    time.sleep(0.15)
    if zh_page:
        tw = fetch_zh_tw_variant_title(zh_page)
        time.sleep(0.15)
        if tw:
            cache[key] = (tw, "zhwiki-tw")
            return cache[key]

    tw_wd = lookup_wikidata_tw_title(key)
    time.sleep(0.2)
    if tw_wd:
        cache[key] = (tw_wd, "wikidata-tw")
        return cache[key]

    cache[key] = ("", "")
    return "", ""


def classify_change(current_zh: str, suggested_tw: str, title_jp: str) -> str:
    """
    判斷是否適合自動套用：
    - same: 正規化後相同，無需變更
    - needs_review_sequel: 原標題含季數/續篇字樣但維基條目為系列主標題，需人工確認避免蓋掉季數
    - auto_safe: 明確的台灣譯名差異，可直接套用
    """
    if not suggested_tw:
        return "none"
    if normalize_key(current_zh) == normalize_key(suggested_tw):
        return "same"
    if (has_sequel_marker(current_zh) or has_sequel_marker(title_jp)) and not has_sequel_marker(suggested_tw):
        return "needs_review_sequel"
    return "auto_safe"


def write_diff_report(diffs: list, mode: str, lo: int, hi: int, report_path: str):
    os.makedirs(os.path.dirname(report_path) or ".", exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    auto_list = [d for d in diffs if d["status"] in ("auto_safe", "applied")]
    review_list = [d for d in diffs if d["status"] == "needs_review_sequel"]

    lines = [
        "# ANIME LOG. 台灣譯名比對報告 (zh-tw)",
        "",
        f"- 產生時間：{now}",
        f"- 執行模式：`{mode}`",
        f"- 檢查年份：`{lo}` – `{hi}`",
        f"- 可自動修正／已修正筆數：**{len(auto_list)}**",
        f"- 含續作季數需人工確認筆數：**{len(review_list)}**",
        "",
        "## 1. 台灣譯名差異清單（可自動修正／已套用）",
        "",
    ]
    if auto_list:
        lines.append("| ID | 年份 | 目前標題 (`titleZh`) | 建議台灣譯名 (`zh-tw`) | 日文原名 (`titleJp`) | 狀態 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for d in auto_list:
            lines.append(
                f"| `{d['id']}` | {d['year']} | {d['current']} | **{d['suggested']}** | {d['titleJp']} | {d['status']} |"
            )
    else:
        lines.append("本次範圍內無偵測到可自動修正的譯名差異。")

    lines.extend([
        "",
        "## 2. 續作／季數標題（建議透過 `overrides.json` 人工確認）",
        "",
    ])
    if review_list:
        lines.append("| ID | 年份 | 目前標題 (`titleZh`) | 維基主條目 (`zh-tw`) | 日文原名 (`titleJp`) |")
        lines.append("| --- | --- | --- | --- | --- |")
        for d in review_list:
            lines.append(
                f"| `{d['id']}` | {d['year']} | {d['current']} | {d['suggested']} | {d['titleJp']} |"
            )
    else:
        lines.append("本次範圍內無需人工確認的續作標題。")

    with open(report_path, "w", encoding="utf-8") as fp:
        fp.write("\n".join(lines) + "\n")
    print(f"已產出差異報告：{report_path}")


def main():
    parser = argparse.ArgumentParser(description="ANIME LOG. 台灣譯名比對與 overrides.json 套用腳本")
    parser.add_argument("--mode", choices=["dry_run", "apply", "overrides_only"], default="dry_run")
    parser.add_argument("--start-year", type=int, default=2020)
    parser.add_argument("--end-year", type=int, default=2024)
    parser.add_argument("--report", default="reports/tw-title-diff.md")
    args = parser.parse_args()

    if args.mode == "overrides_only":
        apply_overrides_to_all_files()
        return

    overrides = load_overrides()
    lo = min(args.start_year, args.end_year)
    hi = max(args.start_year, args.end_year)

    cache = {}
    all_diffs = []
    total_applied = 0

    for year in range(hi, lo - 1, -1):
        filepath = f"data-{year}.json"
        if not os.path.exists(filepath):
            print(f"略過 {filepath}（檔案不存在）")
            continue

        with open(filepath, "r", encoding="utf-8") as fp:
            items = json.load(fp)

        file_changed = 0
        print(f"正在比對 {filepath}（共 {len(items)} 部）...")
        for item in items:
            anime_id = item.get("id") or ""
            if is_field_locked(overrides, anime_id, "titleZh"):
                continue

            title_jp = (item.get("titleJp") or "").strip()
            current_zh = (item.get("titleZh") or "").strip()
            if not title_jp:
                continue

            tw_title, source_tag = resolve_tw_title(title_jp, cache)
            if not tw_title:
                continue

            kind = classify_change(current_zh, tw_title, title_jp)
            if kind in ("none", "same"):
                continue

            status_label = kind
            if kind == "auto_safe" and args.mode == "apply":
                item["titleZh"] = tw_title
                file_changed += 1
                total_applied += 1
                status_label = "applied"

            all_diffs.append({
                "id": anime_id,
                "year": year,
                "current": current_zh,
                "suggested": tw_title,
                "titleJp": title_jp,
                "source": source_tag,
                "status": status_label,
            })

        # 在 apply 模式下同時套用 overrides.json，確保手動修正永遠優先
        if args.mode == "apply":
            ov_changed = apply_overrides_to_items(items, overrides)
            if file_changed > 0 or ov_changed > 0:
                with open(filepath, "w", encoding="utf-8") as fp:
                    json.dump(items, fp, ensure_ascii=False, indent=2)
                print(f"  -> {filepath} 更新台灣譯名 {file_changed} 筆、套用覆寫表 {ov_changed} 筆")

    write_diff_report(all_diffs, args.mode, lo, hi, args.report)
    print(f"\n=== 完成 ({args.mode})：共偵測 {len(all_diffs)} 筆差異，已套用 {total_applied} 筆 ===")


if __name__ == "__main__":
    main()
