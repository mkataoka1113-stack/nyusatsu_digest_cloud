"""
scrapers/tokyo_metro.py

東京都電子調達システム（都庁本体・入札情報サービス、e-procurement.metro.tokyo.lg.jp）から
「発注予定情報」をPlaywrightで取得する。
対象: 業種=3101（解体工事）。

アクセス方式:
  1. indexPbi.jsp で入札情報サービストップを開く
  2. SelectTargetSubmit(3, 3, '_top') で「発注予定情報」検索画面へ
  3. 「業種の一覧表」リンクをクリックして開く実ポップアップ（window.opener経由で親フォームに反映）で
     その他工事(004)を展開 → 解体工事(3101)を選択 → 追加 → 「選択」で親フォームへ反映しポップアップを閉じる
  4. 「検索」リンクをクリックして結果一覧（table.list-data）を取得
  5. ページネーション（td.areaTitle .pagination 内のリンク）があれば追従

注: 「発注予定情報」は契約締結前の案件一覧であり、入札締切・開札日は未確定のため
    bid_deadline / opening_date は空。希望申請期間の終了日を application_deadline とする。

詳細取得: 未通知（known_keys にない）案件は一覧の件名リンク（SelectSubmitNo）から
    「発注予定表」詳細ページを開く。履行場所・履行期間・予定価格(税込)・開札予定日時・
    希望申請期間などが本文テキストに含まれるため detail_text に格納し、
    「案件一覧画面へ戻る」(SelectSubmit(7,1)) で一覧に復帰する（スパイク80で確認）。
"""
import re
import time
from datetime import datetime

from . import BidItem, report_error

PBI_URL     = "https://www.e-procurement.metro.tokyo.lg.jp/indexPbi.jsp"
GYOSHU_CODE = "3101"   # 解体工事（スパイクで確認。3100は平成29・30年度廃止の旧コード）
MAX_DETAILS = 15       # 1回の実行で詳細を開く上限（安全弁）


def _reiwa_to_year(era_year: int) -> int:
    return 2018 + era_year


def _parse_wareki_date(s: str) -> str:
    """「令和8年6月15日」形式をISO日付に変換する"""
    m = re.search(r"令和(\d+)年(\d+)月(\d+)日", s)
    if not m:
        return s.strip()
    year = _reiwa_to_year(int(m.group(1)))
    return f"{year:04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


def _parse_application_deadline(period: str, base_iso_date: str) -> str:
    """「6月15日 ～6月19日」+ 基準日(公表日)から終了日のISO日付を推定する"""
    m = re.search(r"(\d+)月(\d+)日\s*[～~]\s*(\d+)月(\d+)日", period)
    if not m or not base_iso_date:
        return ""
    base_year, base_month = int(base_iso_date[:4]), int(base_iso_date[5:7])
    start_month = int(m.group(1))
    # 12月公告・1月受付のように年をまたぐ案件は、受付の始まりを公告の翌年とみなす（2026-12-24）
    if base_month - start_month >= 6:
        base_year += 1
    end_month, end_day = int(m.group(3)), int(m.group(4))
    year = base_year + 1 if end_month < start_month else base_year
    return f"{year:04d}-{end_month:02d}-{end_day:02d}"


def _parse_results_table(page) -> list[dict]:
    items = []
    rows = page.query_selector_all("table.list-data tbody tr")
    for row in rows:
        cells = row.query_selector_all("td")
        if len(cells) < 11:
            continue
        try:
            cft_issue_date = _parse_wareki_date(cells[0].inner_text().strip())
            contract_no    = cells[1].inner_text().strip()

            link = cells[2].query_selector("a")
            href = (link.get_attribute("href") or "") if link else ""
            m = re.search(r"SelectSubmitNo\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*(\d+)\s*\)", href)
            if m:
                project_name = link.inner_text().strip()
                cont_no      = m.group(1)
                select_expr  = href.replace("javascript:", "").strip()
            else:
                # 詳細へのリンクがない案件は、一覧の情報だけで載せる。受付が終わった案件は、
                # 後からリンクが外れたものなので載せない（載せると古い案件が新着で届き直す。2026-12-24）
                # セルには件名のほかに「【電子】」「※訂正…」の印が入る。件名だけにする
                project_name = re.sub(r"^【電子】\s*|\s*※.*$", "", cells[2].inner_text().strip(), flags=re.S).strip()
                if not project_name or "受付終了" in cells[9].inner_text():
                    print(f"  [tokyo_metro] リンクなし・受付終了のため載せない: {project_name[:30]}")
                    continue
                cont_no      = f"nolink_{cft_issue_date}_{contract_no}"
                select_expr  = ""
            procedure_type = cells[5].inner_text().strip()
            app_period     = cells[8].inner_text().strip()
            org_name       = cells[10].inner_text().strip()

            items.append({
                "key":                  f"tokyometro_{cont_no}",
                "select_expr":          select_expr,
                "project_name":         project_name,
                "contract_no":          contract_no,
                "org_name":             org_name,
                "cft_issue_date":       cft_issue_date,
                "procedure_type":       procedure_type,
                "application_deadline": _parse_application_deadline(app_period, cft_issue_date),
            })
        except Exception as e:
            print(f"  [tokyo_metro] 行解析エラー: {e}")
    return items


def _select_gyoshu_kaitai(ctx, page) -> bool:
    """「業種の一覧表」ポップアップで解体工事(3101)を選択し、親フォームに反映する"""
    try:
        with ctx.expect_page(timeout=15000) as popup_info:
            page.locator("a", has_text="業種の").first.click()
        popup = popup_info.value
        popup.wait_for_load_state("networkidle", timeout=20000)
        popup.select_option('select[name="preCategory"]', "004")
        popup.evaluate("changeDisp(document.forms[0], 'preCategory')")
        popup.wait_for_timeout(300)
        popup.select_option('select[name="preCategory"]', GYOSHU_CODE)
        popup.locator('input[type="button"][value=" 選択 >> "]').click()
        popup.wait_for_timeout(300)
        popup.locator("a.btnS", has_text="選択").click()
        page.wait_for_timeout(500)
        return True
    except Exception as e:
        print(f"  [tokyo_metro] 業種選択エラー: {e}")
        report_error(f"業種の選択に失敗: {e}")
        return False


def _fetch_detail(page, select_expr: str) -> tuple[str, str]:
    """発注予定表の詳細を開き、(本文テキスト, 履行場所) を返す。終了時に一覧へ戻る。"""
    page.evaluate(select_expr)
    page.wait_for_load_state("networkidle", timeout=30000)
    page.wait_for_timeout(800)
    body = page.inner_text("body")
    m = re.search(r"履行場所\s*(.+)", body)
    location = m.group(1).strip() if m else ""
    # 一覧へ戻る
    page.evaluate("SelectSubmit(7,1)")
    page.wait_for_load_state("networkidle", timeout=30000)
    page.wait_for_timeout(500)
    return body, location


def fetch(lookback_days: int = 8, headless: bool = True,
          known_keys: set | None = None) -> list[BidItem]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("[tokyo_metro] playwright がインストールされていないためスキップ")
        return []
    known_keys = known_keys or set()

    print(f"[tokyo_metro] 取得開始（業種={GYOSHU_CODE} 解体工事）")
    raw_items: list[dict] = []

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=headless)
            ctx     = browser.new_context(viewport={"width": 1400, "height": 900})
            page    = ctx.new_page()

            page.goto(PBI_URL, wait_until="networkidle", timeout=30000)
            page.evaluate("SelectTargetSubmit(3, 3, '_top')")
            page.wait_for_load_state("networkidle", timeout=30000)
            page.wait_for_timeout(800)

            if not _select_gyoshu_kaitai(ctx, page):
                browser.close()
                return []

            page.locator("a", has_text="検索").last.click()
            page.wait_for_load_state("networkidle", timeout=30000)
            try:
                page.wait_for_selector("table.list-data, td.all-page", timeout=15000)
            except Exception:
                pass
            page.wait_for_timeout(500)

            count_el = page.query_selector("td.all-page")
            print(f"  → 結果: {count_el.inner_text().strip() if count_el else '(件数不明)'}")

            raw_items.extend(_parse_results_table(page))
            print(f"  → ページ1: {len(raw_items)} 件")

            # ページネーション（次ページへのリンクがあれば追従）
            page_no = 2
            while True:
                next_link = page.locator("td.areaTitle .pagination a", has_text="次").first
                if next_link.count() == 0:
                    break
                next_link.click()
                page.wait_for_load_state("networkidle", timeout=30000)
                before = len(raw_items)
                raw_items.extend(_parse_results_table(page))
                print(f"  → ページ{page_no}: {len(raw_items) - before} 件追加")
                page_no += 1

            # 未通知案件のみ詳細（発注予定表）を開いて本文を取得
            targets = [r for r in raw_items if r["select_expr"] and r["key"] not in known_keys][:MAX_DETAILS]
            if targets:
                print(f"  → 詳細取得対象: {len(targets)} 件")
            for r in targets:
                try:
                    detail_text, location = _fetch_detail(page, r["select_expr"])
                    r["detail_text"] = detail_text
                    r["location"]    = location
                    print(f"    詳細OK: {r['project_name'][:25]}（{len(detail_text)}字）")
                except Exception as e:
                    print(f"    [tokyo_metro] 詳細取得失敗（{r['key']}）: {e}")
                time.sleep(1.0)

            browser.close()

    except Exception as e:
        import traceback
        print(f"[tokyo_metro] スクレイピングエラー: {e}")
        report_error(f"{type(e).__name__}: {e}")
        traceback.print_exc()
        return []

    items: list[BidItem] = [
        BidItem(
            source               = "tokyometro",
            key                  = r["key"],
            project_name         = r["project_name"],
            org_name             = r["org_name"],
            pref_name            = "東京都",
            city_name            = "",
            pref_code            = "13",
            gyoshu_codes         = [GYOSHU_CODE],
            cft_issue_date       = r["cft_issue_date"],
            procedure_type       = r["procedure_type"],
            doc_uri              = PBI_URL,
            attachments          = [],
            location             = r.get("location", ""),
            bid_deadline         = "",
            opening_date         = "",
            application_deadline = r["application_deadline"],
            detail_text          = r.get("detail_text", ""),
        )
        for r in raw_items
    ]
    print(f"[tokyo_metro] 合計 {len(items)} 件")
    return items
