# 入札公告ダイジェスト

入札公告を毎日集め、登録した宛先ごとに条件に合う新着をメールで送る仕組み。GitHub Actions で動く。
くわしい設計と、履歴の掃除の手順は、事務所のワークスペースの `reference/nyusatsu_digest/設計メモと履歴の掃除の手順.md`（このリポジトリの外）にある。

## 動き

- `.github/workflows/digest.yml`：日本時間 8:07・10:07・13:07 に起動する。その日にすでに成功していれば、2回目以降は何もしない
- `nyusatsu_digest/digest.py`：取得 → 新着を `sent_ids.json` に記録 → 宛先ごとにメール → `docs/`（GitHub Pages のダッシュボード）を作る
- 取得元は `nyusatsu_digest/scrapers/` の7本（kkj・pportal・etokyo・tokyo_metro・jkk・chiba・ippi）
- メールが送れなかった宛先があると、記録をコミットした後で実行を「失敗」にする（GitHub の失敗通知で気づける）
- 取得そのものに失敗した取得元は、その日のうちに管理者への取得エラー通知に入れる（各スクレイパーが `report_error()` で控える）
- 取得元ごとの件数を `nyusatsu_digest/source_counts.json` に30日分残す。0件の日が続いたら（kkj 3日、pportal・tokyo_metro 5日、chiba 7日、etokyo 21日）、管理者への取得エラー通知に入れる。続いている間は7日ごとに知らせ直す。jkk・ippi は0件が普通なので見ない。日数は `digest.py` の `ZERO_ALERT_DAYS` で変えられる

## 守ること

- `sent_ids.json`（送信済みの記録）の削除は、検知日（`fetched_date`）から30日で判定する。東京都（都庁本体）だけは、最後に一覧で見た日（`last_seen`）から30日とする（何か月も一覧に残り、届き直すため）。公告日では判定しない。ダミーの記録を書き込まない
- 宛先と設定（`clients.json`・`config.json`）はリポジトリに入れない。本番では GitHub の Secrets から渡す（宛先は `CLIENTS_JSON` を書き出し、Gmail は `GMAIL_FROM`・`GMAIL_TO`・`GMAIL_APP_PASSWORD` を環境変数で）
- 部品の版は `requirements.txt` で固定している
