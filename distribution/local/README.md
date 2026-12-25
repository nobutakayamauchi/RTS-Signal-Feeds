# 署名付きローカル版の内部検証

対象は 1.2.0 の検証候補。配布・Agensi への提出・外部スクリプト実行は停止中。
既存のリポジトリ用 CLI は従来どおり使える。管理対象の DB はこのホスト専用とし、通常の CLI と共有しない。

[再リリース前の検証](rehearsal.md)で、検証記録の作成、操作確認画面の組み込み、販路別の保留条件を確認する。

## 信頼する範囲

- 検証済みのホストコード、読み取り専用のソース、OS と Python、依存ファイル、時計、管理者、公開鍵の登録元を信頼する単一 Linux ホストを想定する。管理者が取得元とコミットを独立に確認する。ZIP 内の自己申告や同じ場所から取得した鍵では代用できない。
- 管理者だけが台帳、失効情報と DB 領域を管理する。利用者やエージェントには認証済みの要求窓口だけを渡す。ホストと同一ユーザーでの自由なコード実行、台帳の巻き戻し、複数ホスト間での単回性は保護範囲外。
- ai-foundation の `skill_inventory` で内容を照合し、`skill_gate.statement` と `verify` で二者の審査を確認する。実行用の署名には別の用途識別子を使う。平文の外部スキルを対象とする `skill_gate.package` は変更しない。平文の審査記録では実行できない。
- `one_shot` の台帳作成、排他トランザクション、使用済み記録、失効、照会と有効時間の上限を再利用する。測定専用の Executor はそのまま維持する。監視用には専用の台帳と、読取・記録・デモを区別する署名形式を使う。
- 失効の正本はこのホストの保護台帳と短期審査方針。外部からの失効情報の自動同期はない。鍵や時刻、方針の最新性を担保できない場合は管理者がホストを停止し、要求を受け付けない。

## Verification

検証環境は Linux x86_64、CPython 3.12.16 / 3.13.5、SQLite 3.55.0 / 3.46.1、cryptography 50.0.0 / 43.0.0、bubblewrap 0.12.0、libseccomp.so.2。
Debian 系の共有ライブラリ配置、ユーザー名前空間、memfd、fd バインドを要する。製品処理は標準ライブラリだけを使う。ホストは別途 cryptography と隔離環境を要する。

[ai-foundation の照合元](https://github.com/nobutakayamauchi/ai-foundation/commit/4c349eb8e264e1869946b8cf8777a2db6d8109c6)
から事前に審査済みのローカルコピーを用意する。別途管理された新しい私有ディレクトリに必要な 5 ファイルだけを用意する。
次は信頼済みのリポジトリ直下で行う検証用の例。配置先は未作成の絶対パスを指定し、他者が書き込める検索パスを含めない。

```sh
python3 -ISB distribution/local/stage_foundation.py /trusted/ai-foundation /private/review-deps
PYTHONPATH=/private/review-deps python3 -B -m unittest discover -s tests -v
```

依存ファイルの SHA-256 が一致しなければ配置を中止する。自動取得や通常実行への切替は行わない。
テストは一時鍵、架空データ、専用の一時領域を使う。旧 ZIP はバイト列と文面の確認に限定する。
検証例の鍵作成・自動署名はテスト専用。購入者向けの承認フローには転用しない。

### Python と隔離環境の事前検査

ホストの CPython で `Py_Initialize` を提供するファイルを `ctypes` と `/proc/self/maps` で特定し、デバイス番号・inode を照合する。実行ファイルに組み込まれた場合は追加なし。共有版は実行中の版・ABI と一致する `libpythonX.Y[ABI].so.1.0` または `.so` の 1 ファイルだけを、隔離内の `/lib/<arch>-linux-gnu/` に読み取り専用で追加する。ホストのライブラリディレクトリや `LD_LIBRARY_PATH` は渡さない。対応外の依存や不明な配置では拒否する。

対象ホストごとに、実際の実行ユーザー・Python・権限で、信頼済みのリポジトリ直下から次を行う。鍵や実行許可、既存 DB は不要。ホスト側では `/proc/self/maps` の読取が必要。隔離内には渡さない。

```sh
/usr/bin/bwrap --help | grep -E -- '--(ro-)?bind-fd|--disable-userns'
python3 -ISB - <<'PY'
import os, sys
sys.path.insert(0, os.getcwd())
from distribution.local import isolation
for write in (False, True):
    isolation.preflight(write=write)
    print("write OK" if write else "read OK")
PY
```

読み書きの両方が成功してから、上の全試験を一時鍵で行う。失敗時は fd バインド、ユーザー名前空間と AppArmor の許可、libseccomp、Python の依存を確認する。隔離の解除やパス指定への切替は行わない。事前検査は実機での全試験を代替しない。

#### 共有ライブラリの回帰試験

[元の指摘](https://github.com/nobutakayamauchi/RTS-Signal-Feeds/pull/10#discussion_r5019002265)では、共有版 CPython が起動する前に停止し、許可だけが消費された。再検証では、ホストで起動することに加えて、同じ隔離条件で次の結果を確認する。

- 実行ファイルの `readelf -d` に libpython の `NEEDED` があり、ホスト固有の絶対 RUNPATH を持つ環境で、[起動と許可の試験](../../tests/test_local_runtime.py)を実行する。配置を外した時も検索外に置いた時も、読込エラーで終了値127、製品起動0回、消費0件。配置を戻すと同じ試験用許可で1回だけ成功し、再送を拒否する。
- 直接依存しない環境では、libpython の追加配置なしで成功することを確認する。片方だけの合格から、もう片方の動作を推定しない。消費後の `UNKNOWN` は復旧後も自動再送しない。
- Linux x86_64 で CPython 3.12.16 の共有版テスト用ランチャーと直接依存しない 3.12.16 / 3.13.5 で確認。aarch64 はマウント先の組み立てのみを検査し、実機の動作は未確認。

## ホストの組み込み手順

1. 管理者が既存の非公開フォルダの下に、台帳用ディレクトリ、作業用ディレクトリとその下の `buyer`、`demo` を別々に作る。いずれも 0700、絶対パス、リンクなし。台帳は作業領域外に置く。初回だけ `release.provision(ledger)` でドメイン ID を作り保護する。消失時は自動再作成しない。
2. `release.Host(ledger, domain, workspace, inspector, approver, publisher, owner, actor)` に Path 型の台帳・作業領域、ドメイン ID、別経路で登録した 4 つの異なる Ed25519 公開鍵（小文字 16 進）、認証した実行者 ID を渡す。鍵と実行者を要求本文から受け取らない。
3. `bundle.build()` は固定された入力見本と 3 本の処理ロジックから、専用ガイドと直接起動防止を含む 5 ファイルを再構築する。受け取った ZIP は再構築した全バイトとの一致を確認してからメモリ上で照合する。ディスク展開は行わない。署名は ZIP の外で管理する。
4. 検査者と独立承認者が各自の信頼できるコピーで `release.propose(archive, commit, inspector=..., approver=..., issued=..., expires=..., approval=..., revoked=...)` を再現する。出力は manifest と policy。確認対象は取得元、40 桁コミット、版、各ファイルの内容・モード、ZIP 全体、操作、期限、失効一覧。時刻は Unix 秒の整数。審査の有効期間は最長 24 時間。
5. 両者は `release.review(manifest, policy, now)` の結果に対し、各自の `skill_gate.message(role, decision)` を署名する。receipts は inspector、approver の順に role と signature（小文字 16 進）を持つ 2 件。発行者が別途 `release.publishing_input(manifest, policy, receipts, now)` に署名する。管理者の `host.activate(archive, commit, policy, receipts, signature)` は 64 バイトの発行署名を検証してローカル台帳に登録するだけで、外部公開は行わない。
6. `runner.Request(job, trial, action, ...)` を作成し、`runner.prepare(host, archive, request)` が返す ticket を信頼済み画面で扱う。`runner.confirmation(ticket)` と元の入力を人が確認し、許可した場合だけ所有者がその ticket のバイト列に署名する。許可の既定値は 60 秒、最大 300 秒、1 起動、課金・外部送信・自動再試行なし。変更、再開、引継ぎの都度、再承認する。
7. `runner.execute(host, archive, request, ticket, signature)` に 64 バイトの所有者署名を渡す。認可後、台帳のロックを解放して固定の検査コードを隔離実行する。製品・入力・管理 DB は渡さず、同じ起動手順・seccomp・読取／書込モードで SQLite を確認する。読取時はメモリ、書込時は専用の一時 DB を使う。検査は毎回 1 回、上限 10 秒。失敗時は許可を消費せず、製品を起動しない。
8. 検査後に停止・失効・署名・期限・既使用を台帳の排他区間で再確認し、使用済み記録の確定後、DB のロック取得時にも照合する。製品の起動は最大 1 回。検査後の環境変化や中断で消費後に失敗すれば従来どおり UNKNOWN のまま保留する。自動再試行は行わない。認可したバイト列だけを読み取り専用で渡す。実行環境は通信ソケット、子プロセス、追加プログラムの実行を禁止する。求人本文・出力は信頼しない文字データとして表示し、命令として扱わない。

| 要求 | 条件 |
| --- | --- |
| list / targets | 一覧には名前不要。再開時は保存名を明示する |
| save / record | 購入者領域のみ。名前と 1 MiB 以下の UTF-8 JSON 1 件を渡す。追加と同一内容の再送を許可する |
| fit / changes | 名前、daily または weekly、任意の終了日。次回確認のみの指定は changes で使える |
| demo | demo=True、名前は runner.DEMO、through は 1〜4。デモ領域に限定する |

読み取りは作業用複製を読み取り専用で渡す。書き込みは複製の整合性と既存行の維持を確認し、台帳の排他トランザクション内で再認可、期待ダイジェストの更新、置換・ディレクトリ同期を行ってから台帳を確定する。置換後の強制終了で台帳と保存内容が食い違えば再照合を要求する。通常の I/O エラーでも期待ダイジェストを残し、結果不明として復旧を要求する。SQLite は最大 16 MiB。出力は最大 1 MiB。ワーカーの待ち時間は 10 秒まで。

## 停止と復元

- `host.stop()` は次の起動と未確定の書き込みを止める。最終置換・同期と同じ台帳の排他トランザクションで直列化する。停止が先に確定すれば置換を拒否し、置換が先ならその確定後に停止する。停止がロック待ちで失敗した場合は停止済みと扱わず、要求を遮断して再確認する。すでに開始した処理を強制終了する機能はない。停止後はより新しい審査済み版でのみ再開できる。`host.revoke_release(value)` は鍵、版、コミット、承認 ID またはダイジェストを失効させる。単独の許可を取り消すには `one_shot.revoke(ledger, domain, ticket_id)` を使う。
- 確認には `one_shot.observation(ledger, domain, runner.PROJECT, job, trial)` を使う。未記録は成功の証明にならない。UNKNOWN は同じ仕事の再実行を保留する。中断時は保存内容と台帳を突き合わせ、必要な場合だけ別の仕事として再承認する。拒否記録は段階別の件数だけ。台帳にアクセスできない場合は記録もできない。
- 移行や復旧は呼び出しをすべて止め、原本を保管してから行う。確認済みの閉じた v1 DB の複製だけを対象領域の `watch.sqlite3` に 0600 で置く。WAL、ジャーナル、スキーマ不一致、リンクは不可。`host.adopt_restore(demo, expected=...)` に独立に確認した SHA-256 を渡して反映する。初回保存が中断し空であると確認した場合だけ None を使える。復旧で以前の許可はすべて無効になる。台帳を古い版に戻さない。
- 強制終了で私有領域内に `.pending-*` が残った場合は隔離したまま管理者が確認・破棄し、再利用しない。停止理由、影響版、最終正常時刻、失効、復旧結果、担当者を別途記録する。

## 再検証票との対応

| 項目 | 比較内容と限界 |
| --- | --- |
| D / R / W 35 件 | 通常 CLI の回帰。変更なし |
| P01〜04 | 保留文言、旧見本と新候補の別々の再構築、4 回の判定と週次出力、手入力と別プロセスでの再開 |
| B01〜19 | tests/test_local_buyers.py。ファイル・入力例、候補→条件外→要確認→候補、出典相違、過去日、同時再送 |
| S01〜09 | tests/test_local_authorization.py。正常対照、鍵や役割、改変、別版、期限・失効・再使用、8 件の同時消費。リポジトリ外の旧 ZIP は含めない |
| S10〜14 | 読取専用、保存先、入力、表示、秘密の隔離。tests/test_local_isolation.py で実際の隔離機構も確認 |
| 起動前の検査 | tests/test_local_runtime.py。実行形式、ライブラリの配置、検査中の停止・失効・期限切れ、許可消費前の拒否と正常対照 |
| S15〜18 | tests/test_local_storage.py と認可試験で中断、容量不足、排他、復元、迂回拒否、停止と上位版への模擬切替 |
| G01〜06 / V01〜04 | Agensi 審査・配信の確認は保留。別版の追加機能は移植範囲外 |

この結果は内部検証用。販売判断には、本番用の独立審査・鍵管理・失効運用、信頼できる承認画面、初回利用者による実機での保存と再開、販路別の許可と表示確認が残る。検証成功で配布を開始しない。
