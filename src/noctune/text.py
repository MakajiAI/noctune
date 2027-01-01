"""Every Japanese string shown to the user lives here (so an English set can be added later)."""

# Conditions before a trial (probe.off_conditions)
GPU_SHORT = "GPU メモリの空きが枠に足りません（空き {free:.1f} GB。枠は {budget:.1f} GB）"
GPU_USED = "ほかのアプリが GPU を使っています（使用率 {util}%。{limit}% 以下になるまで待ちます）"
RAM_LOW = "空き RAM が足りません（{free:.1f} GiB。下限は {limit:.1f} GiB）"
GPU_HOT = "GPU が熱すぎます（{temp} ℃。上限は {limit} ℃）"

# Reasons the watchdog stopped a trial (probe.Watchdog)
TRIP_RAM = "試行中に空き RAM が下限を切ったので打ち切りました（{free:.1f} GiB）"
TRIP_HOT = "試行中に GPU が上限の温度を超えたので打ち切りました（{temp} ℃）"
TRIP_TIME = "1試行の上限時間（{limit}）を過ぎたので打ち切りました"
MINUTES = "{n:.0f} 分"
SECONDS = "{n:.0f} 秒"

# Shown in the report when an engine returns no token counts (speed cannot be measured)
REPORT_BUDGET = "- エンジンが使ってよい GPU メモリの枠：{budget:.1f} GB"
OTHER_BUDGET = "- 枠 {budget} GB で測った {n} 回は、条件が違うので、この報告に入れていません"
WAITED = "- PC が空くのを待った回数：{n} 回、合わせて {minutes:.1f} 分（試行回数には数えていません）"
OVER_BUDGET = "エンジンが枠より多く GPU メモリを使った回が {n} 回あります。小さい GPU では、同じ速さにならないことがあります。"
NO_TOKEN_COUNTS = "エンジンがトークン数を返さなかったため、速さを測れなかった答えが {n} 件あります"

# The overnight run (runner)
ENGINE_ALREADY_RUNNING = ("エンジンがすでに動いています。この道具は自分で起動していないエンジンは止めません。"
                          "ふだん使いのエンジンを止めてから、もう一度実行してください。")
BASELINE_FAILED = ("基準の設定を2回とも正しく測れなかったので、ここで終わります。記録を確かめてください。"
                   "原因を直したら、同じ --out で測り直せます。設定ファイルを変えたときは、新しい --out にしてください。")
REASON_SEP = "／"
ENGINE_STUCK = "エンジンを止めたのにポートが閉じませんでした。古い設定を測ってしまわないよう、ここで終わります。"
SETUP_CHANGED = ("出力先 {out} には、別の設定（エンジン・モデル・問題・幅・基準など）の結果が入っています。"
                 "混ざらないよう、何も起動せずに終わります。新しい出力先を指定してください。")
HEAD_UNREADABLE = "AI の返事から設定を読み取れませんでした"
HEAD_TIMEOUT = "AI の命令が {n:g} 分たっても終わらなかったので止めました"
HEAD_COMMAND_FAILED = "AI の命令が失敗しました（終了コード {code}）：{detail}"
HEAD_NO_REPLY_KEY = "AI の命令の出力に「{key}」の項目がありませんでした：{detail}"
HEAD_GIVEN_UP = "AI の失敗が続いたので、残りは AI に聞かずに選びました"
HEAD_ASKING = "AI に次の設定を聞いています…"
HEAD_FELL_BACK = "    ！ {note}。この回は無作為に選びます"
HEAD_OPEN = ("注意：この AI の頭は、道具を止めていない呼び方です（設定ファイルの [head] tools_off）。"
             "ファイルの書き込みや命令の実行ができるかもしれません。")
HEAD_NAME = "- AI の頭：{name}"
HEAD_WITH_MODEL = "{command}（{model}）"
HEAD_COUNTS = "- 設定を選んだのは：AI が決めた {ai} 回／無作為に切り替えた {fallback} 回"
HEAD_REASON_FALLBACK = "AI ではなく無作為に選びました（{note}）"
RANDOM_REASON = "AI なし：まだ試していない設定から無作為に選びました"
ASK_TITLE = "自動チューナー：止まって指示を待っています"
ROOM_STATE = "GPU：使えるのは {free} GB／ほかのアプリが {used} GB／GPU の使用率 {util}%。今の枠は {budget} GB"
OPTION_WAIT = "[w] 空くまで待つ"
OPTION_CONTINUE = "[c] {budget:.1f} GB の枠で続ける（基準から測り直す）"
OPTION_QUIT = "[q] やめる（あとで同じ --out で続きから）"
ASK_HOW = "この画面でキーを押すか、別の画面で python -m noctune answer --out \"{out}\" wait / continue / quit"
WAIT_CHOSEN = "空くまで待ちます。"
ROOM_BACK = "条件がそろったので、再開します（待った時間 {minutes:.0f} 分）。"
BUDGET_SET = "エンジンが使ってよい GPU メモリの枠：{budget:.1f} GB（一晩の間、この量で測ります）"
BUDGET_SMALLER = "枠を {budget:.1f} GB に小さくして、基準から測り直します。前の枠の結果とは混ぜません。"
NO_ROOM = "PC が空かないまま、時間の上限になったか、やめる指示があったので、ここで終わります。同じ --out で続きから再開できます。"
TRIAL_START = "[{n}] {phase} {name}：{settings}"
TRIAL_ERROR = "    ！ {error}"
TRIAL_DONE = "    → {status}（正解 {correct}/{total}、毎秒 {tps}）"
PROPOSAL_REJECTED = "    提案を断りました：{errors}"
NOT_APPLIED = "エンジンが、頼んだ設定と違う設定で起動したので、測りませんでした（頼んだ値 -> 実際の値。{wrong}）"
PACE_MOVED = ("PC の速さが変わりました（同じ基準の設定で、毎秒 {before:.1f} → {after:.1f}）。"
              "その間の {n} 回は比べられないので、試行回数に数えず、もう一度試せるようにします。")
SEARCH_DONE = "探す段階を終えました（{trials} 回）。"
CONFIRM_START = "最後の確かめ：基準と一番良い候補を交互に測り直します。"

# The morning report (report.py)
REPORT_TITLE = "# 自動チューナーの報告"
REPORT_VERSIONS = "- エンジンの版：{engine}\n- GPU ドライバーの版：{driver}"
NOT_RECORDED = "記録なし"
REPORT_META = "- エンジン：{engine}\n- 探す段階の試行：{trials} 回\n- 探す段階の合格の線：{floor}"
H_SUMMARY = "## 結論"
H_BASELINE = "## 基準（今の設定。始めの2回と、途中で測り直した回）"
H_COMPETITOR = "## 競争相手（エンジン自身の自動調整など、1回ずつ測ったもの）"
H_BEST = "## 一番良い設定"
H_NOT_ADOPTED = "### 一番速かった候補（採用せず）"
H_CONFIRM = "## 最後の確かめ（基準・候補・候補・基準の順に測り直し）"
H_EFFECT = "## 項目ごとの効き（その時の基準を100%とした速さの中央値）"
H_REASONS = "## 頭の提案と理由"
H_PROBLEMS = "## うまくいかなかった試行"
H_CLOSE_APPS = "## これを閉じると条件がそろう"
H_NOTES = "## 注意"
VERDICT = {
    "faster": ("候補は基準より速くなりました。候補の2回とも、確かめに使った基準のどの回よりも速く、"
               "差は基準の揺れの幅より大きくなりました。"),
    "slower": "候補は基準より遅くなりました。基準のままにします。",
    "no_difference": "差はなかった：候補と基準の速さの差は、測るたびの揺れの中に収まりました。基準のままにします。",
    "quality_failed": "候補の全部の回の正解を合わせて比べると、基準より間違いが多かったので、採りません。基準のままにします。",
    "moved": ("最後の確かめの前後で PC の速さが変わったので、候補が速いかどうかを判断できませんでした。"
              "基準のままにします。別の晩に、もう一度測ってください。"),
    "inconclusive": "測り直しの一部で速さを測れなかったため、判断できませんでした。基準のままにします。",
    "baseline_best": "今の設定（基準）より良い候補は見つかりませんでした。今の設定が一番です。",
    "no_candidate": "合格の線を越えた候補がありませんでした。基準のままにします。",
    "baseline_failed": "基準の設定を2回とも正しく測れなかったので、途中で終わりました。",
    "interrupted": ("まだ終わっていません（途中で止めたか、測っている最中です）。"
                    "同じ --out でもう一度実行すると、続きから再開します。"),
    "no_room": ("PC が空くのを待っている間に、時間の上限になったか、やめる指示がありました。"
                "同じ --out でもう一度実行すると、続きから再開します。"),
    "engine_stuck": "エンジンを止めたのにポートが閉じなかったので、途中で終わりました。",
}
COL_RUN = "| 試行 | 状態 | 正解 | 毎秒 | GPU に置けた部品 |\n|---|---|---|---|---|"
COL_EFFECT = "| 値 | 回数 | 基準比の中央値 | 合格の線を越えた回数 |\n|---|---|---|---|"
COL_REASONS = "| 試行 | 設定 | 状態 | 正解 | 毎秒 | 基準比 | 理由 |\n|---|---|---|---|---|---|---|"
PERCENT = "{percent:.1f}%"
NOT_COMPARABLE = "比べられない"
PACE_NOTE = "{before} と {after} の間に、PC の速さが変わりました（同じ基準の設定で、毎秒 {a:.1f} → {b:.1f}）。"
PACE_LOST = "速さが変わった間に測った {n} 回は、基準と比べられないので、候補からも試行回数からも外しました。"
PACE_UNSEEN = "速さがいつ変わったか分からないので、探す段階の {n} 回の速さは当てになりません。"
RIGHT_ANSWERS = "- 正解の平均：候補は {cand:.2f} 問（{nc} 回）、基準は {base:.2f} 問（{nb} 回）。候補が {slack} 問を超えて少なければ採りません"
BELOW_FLOOR = "（合格の線より下）"
COL_PROBLEMS = "| 試行 | 状態 | 内容 |\n|---|---|---|"
NONE_LINE = "（なし）"
BEST_IS_BASELINE = "- 今の設定（基準）のまま：`{settings}`"
DIFF_CONFIRM = "- 基準との差：毎秒 {diff:+.1f}（{percent:+.1f}%）。最後の確かめの候補 {nc} 回と、判定に使った基準 {nb} 回（直前の測り直しを含む）の平均の比べ"
RUN_SEP = "・"
SEARCH_RUNS = "- 探す段階で {n} 回測ったので、平均で比べました：毎秒 {speeds}、正解 {correct}"
DIFF_SEARCH = "- 基準との差：毎秒 {diff:+.1f}（{percent:+.1f}%）。探す段階の {nc} 回と、最初の基準の平均との比べ（目安）"
BEST_NONE = "（合格の線を越えた候補なし）"
BEST_LINE = "- 試行：{name}\n- 設定：`{settings}`\n- 上書き：`{overrides}`\n- 探す段階での速さ：毎秒 {tps}、正解 {correct}/{total}"
SKIPPED_LINES = "結果の表に、読めなかった行が {n} 行ありました（書きかけで止まった行など）。"
SETTINGS_UNCHECKED = "エンジンが頼んだ設定どおりに動いていたかを、確かめられなかった試行が {n} 回あります。"
UNEVEN_SLOTS = ("同じ設定で測った {names} の間で、GPU に置けたモデルの部品の数が {low}〜{high} 個と大きく違いました。"
                "この回どうしの速さの差は、設定ではなくこの違いから来ているかもしれません。")
CANDIDATE_SLOTS = ("最後の確かめで GPU に置けたモデルの部品の数は、基準が約 {base} 個、候補が約 {cand} 個でした。"
                   "設定の違いのせいか、起動したときの GPU メモリの空きのせいかは、この数だけでは分かりません。")
CROWDED_OUT = ("起動の途中でほかのプログラムが GPU メモリを使ったようです。GPU に置けたモデルの部品は、予定の {planned} 個のうち "
               "{placed} 個だけでした。")
CROWDED_AGAIN = "    {why} 測らずに起動し直します。"
CROWDED_STARTS = ("起動の途中でほかのプログラムが GPU メモリを使ったとみられる起動が {n} 回ありました。その起動では測らず、起動し直しました。"
                  "続くときは、GPU を使うほかのアプリを閉じてください。")
BEST_FILE_NOTE = "一番良い設定は best.txt にあります。"
INTERRUPTED = "止めました。同じ --out でもう一度実行すると、続きから再開します。"
REASON_LINE = "- 理由：{reason}"

# A series of nights (nights.py)
IDLE_WAITING = "GPU が空くのを待っています（使用率の平均が {util}% 以下の状態が {minutes:g} 分続いたら始めます）。"
IDLE_NOW = "GPU が空いたので、始めます。"
NIGHT_FIRST = "{name}：設定ファイルの基準から始めます。"
NIGHT_FROM = "{name}：{source} で速いと確かめた設定を基準にして始めます。"
NIGHT_RESUMED = "{name}：途中で止まっていたので、続きから始めます。"
NIGHT_LEFT = "{name} は途中で止まっていますが、設定が変わったので続けられません。新しい晩を始めます。"
REPORT_FIRST = "- この晩の基準：設定ファイルの基準"
REPORT_FROM = "- この晩の基準：{source} で速いと確かめた設定"
REPORT_STANDARD = "- 最初の基準の正解の平均：{standard:.2f} 問。候補がこれより 0.5 問を超えて少なければ採りません"
NIGHTS_TITLE = "# 晩ごとの改善"
NIGHTS_COLUMNS = "| 晩 | 始めの設定（設定ファイルとの違い） | 一番良い候補（始めの設定との違い） | 始めの設定との比 | 結論 |\n|---|---|---|---|---|"
NIGHTS_SAME = "同じ"
NIGHTS_VERDICT = {"faster": "速くなった（次の晩の基準）", "slower": "遅くなった", "no_difference": "差はなかった",
                  "quality_failed": "正しさで不合格", "moved": "PC の速さが変わり、判断できず", "inconclusive": "判断できず",
                  "baseline_best": "始めの設定が一番", "no_candidate": "候補なし", "baseline_failed": "基準を測れず",
                  "interrupted": "途中", "no_room": "途中（空き待ち）", "engine_stuck": "途中（エンジンが止まらず）"}
NIGHTS_NOTE = ("比は、最後の確かめの候補の平均が、判定に使った始めの設定の平均（直前の測り直しを含む）の何％かです。"
               "各晩の report.md の「基準との差」と同じ計算です。晩によって PC の速さが違うので、"
               "掛け合わせた数字は目安です。")

# The command line (cli.py)
CLI_NIGHT = "晩ごとの改善：前の晩までに確かめた設定から、次の一晩を始める（途中の晩があれば続きから）"
CLI_WHEN_IDLE = "GPU がこの分数だけ続けて空いてから始める（分数を書かなければ 10 分）"
CLI_ABOUT = "ローカル LLM のエンジンの設定を、正しさを確かめながら自動で探します。"
CLI_INIT = "見本の設定・問題・AI の頭のファイルを、新しいフォルダに用意する"
INIT_DONE = "用意しました：{folder}\n次に、そのフォルダへ移って試せます：\n  noctune run --config configs/example-fake.toml --out runs/demo"
INIT_NOT_EMPTY = "何も書きませんでした。空のフォルダか、まだないフォルダの名前を指定してください：{folder}"
CLI_RUN = "一晩の測定を始める（同じ --out なら続きから）"
CLI_REPORT = "結果の表から report.md を作り直す"
CLI_ANSWER = "測定が止まって聞いていることに答える（wait＝空くまで待つ、continue＝今の空きで続ける、quit＝やめる）"
NO_QUESTION = "{out} では、今は何も聞いていません。"
NOT_OFFERED = "今の質問では {answer} は選べません。選べるもの：{offered}"
ANSWER_SENT = "返事を渡しました：{answer}"
CLI_COMPARE = "2つの結果を並べて、何回目で速い設定を見つけたかを比べる（--out を2つ）"
COMPARE_TITLE = "# 2つの結果の比べ"
COMPARE_ABOUT = "- {letter}：{name}。{speed}。{who}。{final}。結論：{verdict}"
COMPARE_CHECKED = "最後の測り直しでは、一番良い候補は基準の {percent:.1f}%"
COMPARE_NOT_CHECKED = "最後の測り直しの結果はなし"
COMPARE_SAME = ("比べの結論：差は分かりません。2つの差 {gap:.1f} ポイントは、同じ設定を測ったときの揺れ "
                "{noise:.1f} ポイントの中です。")
COMPARE_GAP = ("比べの結論：{letter} のほうが {gap:.1f} ポイント速く終わりました（同じ設定を測ったときの揺れは "
               "{noise:.1f} ポイント）。1回の比べなので、どちらの頭が良いとまでは言えません。")
COMPARE_SEARCH_ONLY = "（測り直しがそろっていないので、探す段階の一番速い1回どうしの比べです。運が良かっただけの回も混ざります。）"
COMPARE_UNKNOWN = "比べの結論：比べられる速さが、片方または両方にありません。"
COMPARE_UNSEEN = ("比べの結論：分かりません。{letters} の探す段階の途中で、PC の速さが変わっています。"
                  "どの試行が速い時間帯だったか分からず、頭もそれを知らずに選んでいました。")
COMPARE_BASE = "基準は平均 毎秒 {tps:.1f}（2回の開き {spread:.1f}%）"
COMPARE_NO_AI = "AI なし（無作為）"
COMPARE_PARTS = {"engine": "エンジンの設定", "engine_info": "エンジンの中身", "space": "探す幅", "floors": "下限",
                 "baseline": "基準の設定", "competitors": "競争相手", "questions_sha256": "採点の問題"}
COMPARE_GPU_BUDGET = "GPU メモリの枠"
COMPARE_BUDGET = "予算（回数や時間）"
COMPARE_DIFFERENT = "注意：この2つは条件が違います（{names}）。頭の差とは言えません。"
COMPARE_COLUMNS = "| 回 | A | B |\n|---|---|---|"
COMPARE_NOTE = ("表の数字は、その回までに合格した中で一番速い試行が、その時の基準の何％だったかです。\n"
                "一番速い1回には運も入ります。表の数字だけで、どちらの頭が良いとは言えません。")
NO_RESULTS = "{out} に結果の表（results.jsonl）がありません。"
CONFIG_ERROR = "設定ファイルに誤りがあります：{error}"

# Strata would fetch files (engines/strata.py)
WOULD_DOWNLOAD = "ダウンロードが必要なので起動しませんでした（{what}）。先にふだんの方法で一度起動して、用意を済ませてください。"
DOWNLOAD_MODEL = "約 {gb} GB"
DOWNLOAD_ENGINE = "エンジン本体"
PLAN_UNREADABLE = "起動の前に、ダウンロードが要るかどうかを確かめられなかったので、起動しませんでした：{detail}"
