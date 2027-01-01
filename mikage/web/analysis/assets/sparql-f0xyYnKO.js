var e=[{id:`err_empty`,group:`エラーにならず結果が異なる`,name:`結果が 0 件・列が空になる`,words:`出ない 何も出ない 空 0 件 なぜ`,short:`名前の入力誤り・型の違い・空の列。SPARQL ではエラーにならない`,body:[`行を 1 つずつ除いて実行すると、0 件になる原因の行を特定しやすい。よくある原因は次のとおり。`],args:[[`種類:・関係:・属性: の入力誤り`,"`種類:船`・`属性:activity`。候補から選択して入力する"],[`変数の入力誤り`,"SELECT と WHERE で `?名前` が異なると、列が空になる"],[`日時の型`,`"2026-12-01" ではなく "2026-12-01T00:00:00"^^xsd:dateTime`],[`数の型`,'`"100"` ではなく 100。小数は FILTER で比較する'],[`値が空の列`,`OPTIONAL の外に書くと、値のない記録は結果から除かれる`],[`関係の向き`,"向きは左から右。逆向きは `^関係:対象物`"],[`FROM・GRAPH`,`書くと 0 件になるため、削除する`]],see:[`date_filter`,`optional`,`kinds`,`datatype`]},{id:`err_many`,group:`エラーにならず結果が異なる`,name:`件数が多い・同じ行が重複する`,words:`重複 倍 増える 多い 2 倍`,short:`経路の数だけ行が増えている。DISTINCT か 種類: を追加する`,args:[[`2 つの方向へたどっている`,"所属 3 × 拠点 2 = 6 行になる。`COUNT(DISTINCT ?対象物)` で数える"],[`紐付けの行も数えている`,"`?組織 a 種類:組織` を追加する"],[`撮像依頼も数えている`,"`関係:地域` は撮像依頼にもある。`?記録 a 種類:観測記録` を追加する"]],examples:[{title:`種類を付けない場合と付けた場合`,code:`SELECT ?書き方 (COUNT(*) AS ?件数)
WHERE {
  { ?組織 関係:所属 ?対象物 . BIND("種類なし" AS ?書き方) }
  UNION
  { ?組織 a 種類:組織 ; 関係:所属 ?対象物 . BIND("種類あり" AS ?書き方) }
}
GROUP BY ?書き方
ORDER BY ?書き方`}],see:[`count`,`distinct`,`org_links`]},{id:`err_syntax`,group:`エラーメッセージ別`,name:`SPARQL の書き方に誤り`,words:`構文エラー syntax 文法 読めない`,short:`「N 行 M 文字目」付近の記述の誤り`,body:[`「 」の中の語と、その理由を見て修正する。理由が表示されないときは、示された位置の**少し前**を確認する。多いのは次の誤り。`],args:[[`計算に ( ) がない`,`SELECT COUNT(*) → SELECT (COUNT(*) AS ?件数)`],[`「,」で区切っている`,`SELECT ?a, ?b → SELECT ?a ?b`],[`FILTER に ( ) がない`,`FILTER ?長さ > 100 → FILTER(?長さ > 100)`],[`並び順`,`ORDER BY ?件数 DESC → ORDER BY DESC(?件数)`],[`行末の「.」`,`次の行に続けるときは「;」、終えるときは「.」`],[`囲む記号や先頭の記号がない`,`文字は "停泊"、変数は ?名前、種類は 種類:組織`],[`全角の記号`,`全角の空白・（ ）・＝ は半角で書く`],[`末尾の「;」`,`文の末尾には何も付けない`]],see:[`first`,`sql_table`,`sql_words`]},{id:`err_bracket`,group:`エラーメッセージ別`,name:`括弧・引用符の閉じ忘れ`,words:`{ } ( ) 閉じていない 途中で終わる`,short:`{ と }、( と )、" と " の数をそろえる`,body:["示された位置は、閉じていない括弧の開始位置。OPTIONAL・FILTER NOT EXISTS・副問い合わせの `}` の閉じ忘れが多い。"],see:[`err_syntax`,`subquery`]},{id:`err_prefix`,group:`エラーメッセージ別`,name:`不明な接頭辞`,words:`Prefix not found : コロン 名前空間`,short:`「:」の前の名前が、使用可能な接頭辞にない`,body:["使用可能な接頭辞は `種類:` `関係:` `属性:` `行:`、`地域:` `組織:` など種類の名前と、`rdf:` `rdfs:` `xsd:`。",'種類の名前には空白を入れない（`AI結果:`）。値に「:」が含まれるときは " で囲む。'],see:[`prefix`,`iri`,`kinds`]},{id:`err_group`,group:`エラーメッセージ別`,name:`GROUP BY にない変数`,words:`unbound 集計 まとめる variable`,short:`SELECT の ?名前 を GROUP BY に追加するか、集計の関数で囲む`,body:["まとめた後は 1 つのまとまりに値が複数あるため、そのままでは取得不可。GROUP BY に追加するか、`(SAMPLE(?名前) AS ?対象物名)` のように書く。","GROUP BY で計算した値は `GROUP BY (式 AS ?名前)` と名前を付け、SELECT には `?名前` を書く。"],see:[`group_by`,`sample_fn`]},{id:`err_function`,group:`エラーメッセージ別`,name:`不明な関数`,words:`The custom function is not supported 関数がない 使えない`,short:`SPARQL にない関数を使っている`,body:["接頭辞の付いた関数は `xsd:integer` などの型の変換だけ。MIKAGE の関数（DAYS_BETWEEN・IN_AOI など）は SQL で使う。"],see:[`casts`,`which`]},{id:`err_readonly`,group:`エラーメッセージ別`,name:`読み取り以外は実行不可`,words:`INSERT DELETE UPDATE LOAD 書き込み 変更`,short:`記録を変更する文は実行不可。実行可能なのは SELECT・ASK・CONSTRUCT・DESCRIBE のみ`,body:[`記録の追加と修正は MIKAGE の画面か、ダッシュボードの入力の部品で行う。`],see:[`select`,`ask`,`construct`]},{id:`err_service`,group:`エラーメッセージ別`,name:`SERVICE は使用不可`,words:`外部 サーバー Wikidata`,short:`外部のサーバーへの問い合わせは不可`,body:[`業務の問い合わせの内容を外部へ送信しないため、使用不可にしている。`],see:[`graph`]},{id:`err_panel`,group:`エラーメッセージ別`,name:`CONSTRUCT・DESCRIBE はパネルに表示不可`,words:`ダッシュボード パネル 図`,short:`パネルの問いは SELECT で書く`,body:[`ダッシュボードにつながりの図を表示するときは、パネル「ネットワーク図」を使う。`],see:[`board`,`howto_graph`]},{id:`err_limit`,group:`エラーメッセージ別`,name:`件数が上限を超過`,words:`100,000 中止 多すぎる 読み込み`,short:`1 つの表から読み込む行数が上限を超過。種類: を絞り込むか、読み込み条件を指定する`,body:["まず、不要な `属性:` や述語の変数（`?関係`）を削除し、読み込む表を減らす。",`期間などで絞り込むには、「SQL」の表の一覧にある「読み込み条件」を使う。FILTER は読み込んだ後に適用されるため、上限の対策にはならない。`],see:[`reading`]}],t=`?記録 a 種類:観測記録`,n=[{id:`count`,group:`集計`,name:`COUNT`,keys:[`COUNT`],words:`件数 数える 個数 行数`,short:`件数を数える。重複を除くなら COUNT(DISTINCT ?名前)`,form:`(COUNT(*) AS ?件数)
(COUNT(DISTINCT ?対象物) AS ?対象物の数)`,examples:[{code:`SELECT (COUNT(*) AS ?記録の数) (COUNT(DISTINCT ?対象物) AS ?対象物の数)\nWHERE { ${t} ; 関係:対象物 ?対象物 }`,part:`(COUNT(DISTINCT ?対象物) AS ?対象物の数)`}],notes:[`つながりを 2 方向へたどると、組み合わせの数だけ行が増える。別々に数えるときは DISTINCT を付ける。`],see:[`group_by`,`distinct`,`howto_count`]},{id:`sum`,group:`集計`,name:`SUM・AVG`,keys:[`SUM`,`AVG`],words:`合計 平均 足す`,short:`合計と平均`,form:`(SUM(?数) AS ?合計)
(AVG(?長さ) AS ?平均)`,examples:[{code:`SELECT ?種別 (SUM(?数) AS ?合計) (AVG(?数) AS ?平均)\nWHERE { ${t} ; 属性:KIND ?種別 ; 属性:QUANTITY ?数 }\nGROUP BY ?種別\nORDER BY DESC(?合計) ?種別`,part:`(SUM(?数) AS ?合計)`}],notes:[`SQL と異なり、空や文字が 1 つでも混在すると結果が空になる。値のある記録に絞り込んでから集計する。`],see:[`optional`,`coalesce`,`round`]},{id:`min_max`,group:`集計`,name:`MIN・MAX`,keys:[`MIN`,`MAX`],words:`最小 最大 最初 最後 最新`,short:`最も小さい値・大きい値。日時なら最初と最後`,examples:[{code:`SELECT ?対象物名 (MIN(?日時) AS ?最初) (MAX(?日時) AS ?最後)\nWHERE { ${t} ; 関係:対象物/rdfs:label ?対象物名 ; 属性:IMAGE_TIME ?日時 }\nGROUP BY ?対象物名\nORDER BY ?対象物名`,part:`(MAX(?日時) AS ?最後)`}],notes:[`同じ行の他の列（最後の記録の活動など）は、同時には取得不可。`],see:[`howto_latest`]},{id:`group_concat`,group:`集計`,name:`GROUP_CONCAT`,keys:[`GROUP_CONCAT`,`SEPARATOR`],words:`つなげる 並べる 1 つの欄 カンマ区切り LISTAGG`,short:`まとめた値を 1 つの文字列に連結する`,form:`(GROUP_CONCAT(DISTINCT ?名前; SEPARATOR="、") AS ?一覧)`,body:[`区切りの前は「,」ではなく「;」。SEPARATOR を書かないと空白で区切る。`,`連結する順を指定するには、内側の SELECT で並べておく。`],examples:[{code:`SELECT ?組織名 (GROUP_CONCAT(?対象物名; SEPARATOR="、") AS ?所属)
WHERE {
  { SELECT ?組織名 ?対象物名
    WHERE { ?組織 a 種類:組織 ; rdfs:label ?組織名 ; 関係:所属/rdfs:label ?対象物名 }
    ORDER BY ?対象物名 }
}
GROUP BY ?組織名
ORDER BY ?組織名`,part:`(GROUP_CONCAT(DISTINCT ?対象物名; SEPARATOR="、") AS ?所属)`}],see:[`group_by`,`subquery`]},{id:`sample_fn`,group:`集計`,name:`SAMPLE`,keys:[`SAMPLE`],words:`どれか 1 つ 代表`,short:`まとまりの中の任意の 1 つ。どれになるかは不定`,body:[`まとまりの中で必ず同じ値の列（名前など）を、GROUP BY に追加せずに取得するときに使う。`],examples:[{code:`SELECT ?対象物 (SAMPLE(?名前) AS ?対象物名) (COUNT(*) AS ?件数)\nWHERE { ${t} ; 関係:対象物 ?対象物 . ?対象物 rdfs:label ?名前 }\nGROUP BY ?対象物\nORDER BY DESC(?件数) ?対象物`}],see:[`group_by`]},{id:`contains`,group:`文字`,name:`CONTAINS・STRSTARTS・STRENDS`,keys:[`CONTAINS`,`STRSTARTS`,`STRENDS`],words:`含む 始まる 終わる 部分一致 前方一致 後方一致 LIKE`,short:`文字を含むか、その文字で始まるか・終わるか`,form:`CONTAINS(文字, 探す文字)
STRSTARTS(文字, 先頭の文字)
STRENDS(文字, 末尾の文字)`,examples:[{code:`SELECT ?名前
WHERE {
  ?組織 a 種類:組織 ; rdfs:label ?名前 .
  FILTER(STRSTARTS(?名前, "第") && STRENDS(?名前, "隊"))
}
ORDER BY ?名前`,part:`FILTER(CONTAINS(?名前, "丸"))`}],notes:["記録の ID で絞り込むときは、`STR(?記録)` で文字に変換してから比較する。"],see:[`regex`,`text_filter`,`sql_like`]},{id:`regex`,group:`文字`,name:`REGEX`,keys:[`REGEX`],words:`正規表現 パターン 大文字小文字`,short:`正規表現に一致するか。"i" で大文字と小文字を区別しない`,form:`REGEX(文字, 正規表現)
REGEX(文字, 正規表現, "i")`,args:[[`^・$`,`先頭・末尾`],[`.・.*`,`任意の 1 文字・任意の文字数`],[`[0-9]+`,`数字の並び`],[`(港|基地)`,`どちらか`]],examples:[{code:`SELECT ?名前
WHERE {
  ?対象物 a 種類:対象物 ; rdfs:label ?名前 .
  FILTER(REGEX(?名前, "(丸|隊)$"))
}
ORDER BY ?名前`,part:`FILTER(REGEX(?名前, "(丸|隊)$"))`}],notes:["`\\d` は、文字の中では `\\\\d` と 2 つ重ねて書く。"],see:[`contains`,`replace`]},{id:`replace`,group:`文字`,name:`REPLACE`,keys:[`REPLACE`],words:`置き換え 置換 消す`,short:`正規表現に一致する部分を置き換える`,form:`REPLACE(文字, 正規表現, 置き換える文字)`,body:["SQL の REPLACE と異なり、2 つ目の値は正規表現。( ) で囲んだ部分は `$1` で参照可能。"],examples:[{code:`SELECT ?名前 (REPLACE(?名前, "丸$", "") AS ?短い名前)
WHERE { ?対象物 a 種類:対象物 ; rdfs:label ?名前 }
ORDER BY ?名前`,part:`REPLACE(?名前, "丸$", "")`}],see:[`regex`]},{id:`concat`,group:`文字`,name:`CONCAT`,keys:[`CONCAT`],words:`つなぐ 結合 連結 文字を足す`,short:`文字を連結する。数や日時は STR( ) で文字に変換してから指定`,form:`CONCAT(文字, 文字, …)`,examples:[{code:`SELECT ?記録 (CONCAT(?種別, "（", STR(?長さ), " m）") AS ?表示)\nWHERE { ${t} ; 属性:KIND ?種別 ; 属性:LENGTH_M ?長さ }\nORDER BY ?記録\nLIMIT 3`,part:`(CONCAT(?種別, "（", STR(?長さ), " m）") AS ?表示)`}],notes:["数をそのまま指定すると結果が空になる。`||` は「または」の意味で、文字の連結には使用不可。"],see:[`str`,`group_concat`]},{id:`strlen`,group:`文字`,name:`STRLEN・SUBSTR`,keys:[`STRLEN`,`SUBSTR`],words:`文字数 長さ 切り出す 一部 何文字目`,short:`文字数と、何文字目からの切り出し`,form:`STRLEN(文字)
SUBSTR(文字, 開始位置, 文字数)`,body:["開始位置は 1 から数える。文字数を省略すると末尾まで。日時は `STR(?日時)` で文字に変換してから切り出す。"],examples:[{code:`SELECT ?名前 (STRLEN(?名前) AS ?文字数) (SUBSTR(?名前, 1, 2) AS ?頭)
WHERE { ?地域 a 種類:地域 ; rdfs:label ?名前 }
ORDER BY ?名前`,part:`SUBSTR(?名前, 1, 2)`}],see:[`strbefore`,`str`]},{id:`strbefore`,group:`文字`,name:`STRBEFORE・STRAFTER`,keys:[`STRBEFORE`,`STRAFTER`],words:`より前 より後 区切り 分ける 大分類`,short:`指定した文字より前・後の部分`,form:`STRBEFORE(文字, 区切り)
STRAFTER(文字, 区切り)`,examples:[{title:`種別「船舶 > 貨物船」を分ける`,code:`SELECT DISTINCT ?種別 (STRBEFORE(?種別, " > ") AS ?大分類) (STRAFTER(?種別, " > ") AS ?小分類)\nWHERE { ${t} ; 属性:KIND ?種別 }\nORDER BY ?種別`,part:`STRBEFORE(?種別, " > ")`}],notes:["区切りがなければ空の文字になる。分類の階層は `関係:分類/関係:上位` でたどるほうが確実。"],see:[`strlen`,`howto_class`]},{id:`ucase`,group:`文字`,name:`UCASE・LCASE`,keys:[`UCASE`,`LCASE`],words:`大文字 小文字 UPPER LOWER`,short:`英字を大文字・小文字にそろえる`,examples:[{code:`SELECT (UCASE("Img-1") AS ?大文字) (LCASE("Img-1") AS ?小文字)
WHERE { }`}],see:[`filter`,`regex`]},{id:`round`,group:`数`,name:`ROUND・CEIL・FLOOR・ABS`,keys:[`ROUND`,`CEIL`,`FLOOR`,`ABS`],words:`四捨五入 切り上げ 切り捨て 絶対値 小数 桁`,short:`四捨五入・切り上げ・切り捨て・絶対値`,body:["ROUND に桁数は指定不可。小数 1 桁なら `ROUND(?値 * 10) / 10` と書く。"],examples:[{code:`SELECT ?長さ (ROUND(?長さ) AS ?四捨五入) (CEIL(?長さ) AS ?切り上げ) (FLOOR(?長さ) AS ?切り捨て)\nWHERE { ${t} ; 属性:LENGTH_M ?長さ . FILTER(?長さ < 170) }\nORDER BY ?長さ\nLIMIT 3`,part:`(ROUND(?長さ * 10) / 10 AS ?長さ1桁)`}],see:[`arith`,`howto_bins`]},{id:`arith`,group:`数`,name:`+ - * /（計算）`,keys:[`-`],words:`足す 引く 掛ける 割る 四則演算 割り算`,short:`四則演算。整数どうしの割り算も小数になる`,form:`(?長さ * 3.28 AS ?フィート)`,examples:[{code:`SELECT (7 / 2 AS ?商) (FLOOR(7 / 2) AS ?整数の商) (7 - 2 * 3 AS ?差)
WHERE { }`}],notes:["`?名前*` や `関係:上位+` の * と + は、つながりのたどり方の意味になる。計算では前後に空白を入れる。","余りを求める演算子はない。`?a - FLOOR(?a / 7) * 7` で計算する。"],see:[`round`,`path_plus`]},{id:`date_parts`,group:`日時`,name:`YEAR・MONTH・DAY・HOURS・MINUTES・SECONDS`,keys:[`YEAR`,`MONTH`,`DAY`,`HOURS`,`MINUTES`,`SECONDS`],words:`年 月 日 時 分 秒 取り出す`,short:`日時から年・月・日・時・分・秒を取り出す`,form:`YEAR(日時)
HOURS(日時)`,examples:[{title:`時間帯ごとの件数`,code:`SELECT ?時 (COUNT(*) AS ?件数)\nWHERE { ${t} ; 属性:IMAGE_TIME ?日時 }\nGROUP BY (HOURS(?日時) AS ?時)\nORDER BY ?時`,part:`GROUP BY (HOURS(?日時) AS ?時)`}],notes:[`曜日を求める関数はない。曜日で比較するときは SQL の WEEKDAY を使う。`],see:[`date_filter`,`howto_month`]},{id:`now`,group:`日時`,name:`NOW・ADJUST`,keys:[`NOW`,`ADJUST`],words:`今 現在 今日 日本時間 世界時 UTC 時差`,short:`現在の日時。世界時のため、日本時間に変換して使う`,form:`ADJUST(NOW(), "PT9H"^^xsd:dayTimeDuration)`,body:["`NOW()` は世界時（UTC）を返す。記録の日時は日本時間で時差の情報がないため、`?日時 >= NOW()` のようにそのまま比較すると、現在に近い日時の行が漏れる。","ADJUST で日本時間に変換し、さらに `STR( )` で文字に変換してから比較する。"],examples:[{code:`SELECT (ADJUST(NOW(), "PT9H"^^xsd:dayTimeDuration) AS ?今の日本時間)
WHERE { }`,part:`ADJUST(NOW(), "PT9H"^^xsd:dayTimeDuration)`,varies:`実行した時刻で変わる`}],see:[`howto_recent`,`date_filter`]},{id:`date_diff`,group:`日時`,name:`日時の差と長さ`,keys:[`XSD:DAYTIMEDURATION`,`XSD:YEARMONTHDURATION`,`XSD:DURATION`],words:`引き算 何日 何時間 期間 経過 duration`,short:`日時どうしの引き算は PT12H45M（12 時間 45 分）の形の長さになる`,form:`?後 - ?前
?後 - ?前 >= "PT12H"^^xsd:dayTimeDuration`,args:[[`P30D`,`30 日`],[`PT6H・PT30M`,`6 時間・30 分`],[`P1DT12H`,`1 日と 12 時間`],[`P1M・P1Y`,`1 か月・1 年（xsd:yearMonthDuration）`]],examples:[{title:`撮像から登録まで 12 時間以上かかった記録`,code:`SELECT ?記録 (?登録 - ?撮像 AS ?かかった時間)\nWHERE {\n  ${t} ; 属性:IMAGE_TIME ?撮像 ; 属性:CREATED_AT ?登録 .\n  FILTER(?登録 - ?撮像 >= "PT12H"^^xsd:dayTimeDuration)\n}\nORDER BY ?記録`,part:`FILTER(?後 - ?前 >= "PT12H"^^xsd:dayTimeDuration)`}],notes:[`長さを数に変換する関数はなく、平均も計算不可。日数・時間数を数で扱うときは、SQL の DAYS_BETWEEN・HOURS_BETWEEN を使う。`],see:[`now`,`which`]},{id:`if`,group:`条件と空`,name:`IF`,keys:[`IF`],words:`もし 場合分け CASE 条件`,short:`条件を満たすときの値と、満たさないときの値`,form:`IF(条件, 満たすときの値, 満たさないときの値)`,examples:[{code:`SELECT ?大きさ (COUNT(*) AS ?件数)\nWHERE { ${t} ; 属性:LENGTH_M ?長さ }\nGROUP BY (IF(?長さ >= 100, "100 m 以上", "100 m 未満") AS ?大きさ)\nORDER BY ?大きさ`,part:`IF(?長さ >= 100, "100 m 以上", "100 m 未満")`}],body:[`3 つ以上に分けるときは、最後の値にさらに IF を書く。`],see:[`bind`,`coalesce`]},{id:`coalesce`,group:`条件と空`,name:`COALESCE`,keys:[`COALESCE`],words:`空 置き換え NVL IFNULL なければ 0`,short:`空でない最初の値。空のときの代わりの値を指定する`,form:`COALESCE(?名前, 代わりの値)`,examples:[{code:`SELECT ?記録 (COALESCE(?備考, "（なし）") AS ?備考の表示)\nWHERE {\n  ${t} .\n  OPTIONAL { ?記録 属性:NOTE ?備考 }\n}\nORDER BY ?記録\nLIMIT 4`,part:`COALESCE(?備考, "（なし）")`}],see:[`optional`,`bound`]},{id:`bound`,group:`条件と空`,name:`BOUND`,keys:[`BOUND`],words:`空か 値がある IS NULL IS NOT NULL`,short:`値があるか。空の行は !BOUND(?名前)`,form:`FILTER(BOUND(?備考))
FILTER(!BOUND(?備考))`,examples:[{title:`長さのない記録`,code:`SELECT ?記録\nWHERE {\n  ${t} .\n  OPTIONAL { ?記録 属性:LENGTH_M ?長さ }\n  FILTER(!BOUND(?長さ))\n}\nORDER BY ?記録`,part:`FILTER(!BOUND(?長さ))`}],see:[`optional`,`exists`]},{id:`str`,group:`型をそろえる`,name:`STR`,keys:[`STR`,`XSD:STRING`],words:`文字にする 変換 キャスト`,short:`数・日時・記録を文字に変換する`,form:`STR(?値)`,examples:[{code:`SELECT ?記録 (STR(?記録) AS ?記録の文字) (STR(?日時) AS ?日時の文字)\nWHERE { ${t} ; 属性:IMAGE_TIME ?日時 }\nORDER BY ?記録\nLIMIT 2`}],notes:['記録は `urn:mikage:観測記録:R-01` の形になる。ID のみが必要なときは `STRAFTER(STR(?記録), "観測記録:")` か、`属性:OBS_ID` を使う。'],see:[`concat`,`casts`]},{id:`casts`,group:`型をそろえる`,name:`xsd:integer・xsd:double など`,keys:[`XSD:`,`XSD:INTEGER`,`XSD:DOUBLE`,`XSD:DECIMAL`,`XSD:FLOAT`,`XSD:BOOLEAN`],words:`数にする 変換 キャスト CAST TO_NUMBER 型`,short:`xsd:型(値) で型を変換する。変換に失敗すると空になる`,args:[[`xsd:integer( )`,`整数（小数は切り捨て）`],[`xsd:double( )・xsd:decimal( )`,`小数`],[`xsd:dateTime( )・xsd:date( )`,`日時・日付`],[`xsd:boolean( )`,`正しい・正しくない`]],examples:[{code:`SELECT (xsd:integer("12") + 1 AS ?整数) (xsd:integer(9.7) AS ?切り捨て) (xsd:date("2026-12-26T09:30:00"^^xsd:dateTime) AS ?日付) (xsd:integer("なし") AS ?変えられない)
WHERE { }`}],see:[`str`,`values_text`]},{id:`datatype`,group:`型をそろえる`,name:`DATATYPE・isIRI・isLITERAL・isNUMERIC`,keys:[`DATATYPE`,`ISIRI`,`ISURI`,`ISLITERAL`,`ISNUMERIC`,`ISBLANK`,`LANG`,`LANGMATCHES`,`SAMETERM`],words:`型を調べる 記録か値か 数か`,short:`値の型と、記録・値・数のどれに該当するかを調べる`,args:[[`DATATYPE(?値)`,`型（xsd:integer・xsd:dateTime など）`],[`isIRI(?値)`,`記録か`],[`isLITERAL(?値)`,`文字・数・日時か`],[`isNUMERIC(?値)`,`数か`],[`LANG(?値)`,`言語タグ。MIKAGE の文字には付いていない`],[`isBLANK・sameTerm`,`名前のない点か・型まで同じか`]],examples:[{title:`比較しても 0 件になるときに、型を確認する`,code:`SELECT ?日時 (DATATYPE(?日時) AS ?型) ?長さ (isNUMERIC(?長さ) AS ?数か)\nWHERE { ${t} ; 属性:IMAGE_TIME ?日時 ; 属性:LENGTH_M ?長さ }\nORDER BY ?記録\nLIMIT 1`}],see:[`casts`,`err_empty`]},{id:`iri_fn`,group:`型をそろえる`,name:`IRI`,keys:[`IRI`,`URI`,`ENCODE_FOR_URI`],words:`ID から記録 組み立てる URL`,short:`文字から記録を作成する`,form:`IRI(CONCAT("urn:mikage:地域:", ?地域ID))`,examples:[{title:`撮像依頼の地域の ID から、地域の名前を取得する`,code:`SELECT ?依頼 ?地域名
WHERE {
  ?依頼 a 種類:撮像依頼 ; 属性:NAMED_AREA_ID ?地域ID .
  BIND(IRI(CONCAT("urn:mikage:地域:", ?地域ID)) AS ?地域)
  ?地域 rdfs:label ?地域名 .
}
ORDER BY ?依頼`}],notes:["通常は `関係:地域` でたどれば十分。関係として定義されていない ID の列を結合するときに使う。"],see:[`iri`,`relations`]},{id:`other_functions`,group:`その他`,name:`その他の関数`,keys:[`RAND`,`UUID`,`STRUUID`,`MD5`,`SHA1`,`SHA256`,`SHA384`,`SHA512`,`BNODE`,`STRDT`,`STRLANG`,`TZ`,`TIMEZONE`],words:`乱数 ハッシュ 時差`,short:`乱数・ハッシュ・型や言語タグを付ける関数`,args:[[`RAND( )`,"0 以上 1 未満の乱数。`ORDER BY RAND()` で無作為に並べる"],[`UUID( )・STRUUID( )`,`新しい ID`],[`MD5( )・SHA1( )・SHA256( )・SHA384( )・SHA512( )`,`ハッシュ`],[`STRDT(文字, 型)・STRLANG(文字, 言語)`,`型・言語タグを付ける`],[`TZ( )・TIMEZONE( )`,`日時の時差の情報。記録の日時には付いていない`],[`BNODE( )`,`名前のない点を作成する（CONSTRUCT 用）`]],see:[`casts`,`now`]}],r=[{id:`howto_below`,group:`たどる`,name:`ある地域と、その下のすべての記録を探す`,words:`配下 傘下 下の地域 含む 階層`,short:`関係:上位* で、自分と下のすべてに広げる`,examples:[{code:`SELECT ?地域名 ?記録
WHERE {
  ?地域 関係:上位* 地域:NA-1 ; rdfs:label ?地域名 .
  ?記録 a 種類:観測記録 ; 関係:地域 ?地域 .
}
ORDER BY ?地域名 ?記録`,part:`?地域 関係:上位* 地域:NA-1 .`}],see:[`path_plus`,`parent`]},{id:`howto_chain`,group:`たどる`,name:`組織 → 所属 → 観測記録と、複数の段をたどる`,words:`経路 つなげる 組織の観測 最近どこにいたか`,short:`行を 1 段ずつ追加する`,examples:[{title:`組織に属する対象物が、どこで観測されたか`,code:`SELECT ?組織名 ?地域名 (COUNT(?記録) AS ?件数)
WHERE {
  ?組織 a 種類:組織 ; rdfs:label ?組織名 ; 関係:所属 ?対象物 .
  ?記録 a 種類:観測記録 ; 関係:対象物 ?対象物 ; 関係:地域/rdfs:label ?地域名 .
}
GROUP BY ?組織名 ?地域名
ORDER BY ?組織名 ?地域名`}],see:[`triple`,`path_seq`]},{id:`howto_together`,group:`たどる`,name:`同じ画像に写っていた組み合わせを探す`,words:`共起 一緒 同時 ペア 組`,short:`同じ ?画像 を 2 つの記録に書く`,body:["`STR(?a) < STR(?b)` で、同じ組の重複と、同じ記録どうしの組を除く。"],examples:[{code:`SELECT ?名前1 ?名前2 (COUNT(DISTINCT ?画像) AS ?画像の数)
WHERE {
  ?記録1 関係:画像 ?画像 ; 関係:対象物 ?対象物1 .
  ?記録2 関係:画像 ?画像 ; 関係:対象物 ?対象物2 .
  FILTER(STR(?対象物1) < STR(?対象物2))
  ?対象物1 rdfs:label ?名前1 .
  ?対象物2 rdfs:label ?名前2 .
}
GROUP BY ?名前1 ?名前2
ORDER BY DESC(?画像の数) ?名前1 ?名前2`}],see:[`path_inverse`,`sql_join`]},{id:`howto_between`,group:`たどる`,name:`2 つの記録の間にあるものを探す`,words:`経由 仲立ち 共通 つながりの理由`,short:`間を ?間 と書き、両側から同じものを指す`,examples:[{title:`あさひ丸と横須賀港の両方につながるもの`,code:`SELECT ?間 ?種類
WHERE {
  ?間 (関係:所属|関係:対象物) 対象物:T-1 .
  ?間 (関係:拠点|関係:地域) 地域:NA-2 .
  ?間 a ?種類 .
}
ORDER BY ?間`}],see:[`path_or`,`any_relation`]},{id:`howto_class`,group:`たどる`,name:`大分類ごとに数える`,words:`分類体系 上の分類 船舶 まとめる`,short:`関係:分類/関係:上位* で、上位の分類にも計上する`,examples:[{title:`すべての段の分類ごとの件数`,code:`SELECT ?分類名 (COUNT(DISTINCT ?記録) AS ?件数)
WHERE {
  ?記録 a 種類:観測記録 ; 関係:分類/関係:上位* ?分類 .
  ?分類 rdfs:label ?分類名 .
}
GROUP BY ?分類名
ORDER BY DESC(?件数) ?分類名`},{title:`「船舶」とその下のみ`,code:`SELECT ?記録 ?種別
WHERE {
  ?記録 a 種類:観測記録 ; 属性:KIND ?種別 ; 関係:分類/関係:上位*/rdfs:label "船舶" .
}
ORDER BY ?記録
LIMIT 4`,part:`?記録 関係:分類/関係:上位*/rdfs:label "船舶" .`}],see:[`path_plus`,`count`]},{id:`howto_missing`,group:`ないものを探す`,name:`紐付いていないものを探す`,words:`漏れ 欠け 未登録 所属なし 孤立`,short:`FILTER NOT EXISTS で、つながりのないものを残す`,examples:[{title:`画像のない撮像依頼`,code:`SELECT ?依頼 ?名前
WHERE {
  ?依頼 a 種類:撮像依頼 ; rdfs:label ?名前 .
  FILTER NOT EXISTS { ?依頼 関係:撮像 ?画像 }
}
ORDER BY ?依頼`},{title:`どの組織の拠点でもない地域`,code:`SELECT ?地域 ?名前
WHERE {
  ?地域 a 種類:地域 ; rdfs:label ?名前 .
  FILTER NOT EXISTS { ?組織 a 種類:組織 ; 関係:拠点 ?地域 }
}
ORDER BY ?地域`}],see:[`exists`,`minus`]},{id:`howto_new`,group:`ないものを探す`,name:`12 月に初めて現れた対象物を探す`,words:`新規 初出 初めて それまでなかった 増えた`,short:`期間内の記録があり、それ以前の記録がないもの`,examples:[{title:`その地域では初めての対象物`,code:`SELECT ?地域名 ?対象物名 ?日時
WHERE {
  ?記録 a 種類:観測記録 ; 関係:対象物 ?対象物 ; 関係:地域 ?地域 ; 属性:IMAGE_TIME ?日時 .
  FILTER(?日時 >= "2026-12-01T00:00:00"^^xsd:dateTime)
  FILTER NOT EXISTS {
    ?前 a 種類:観測記録 ; 関係:対象物 ?対象物 ; 関係:地域 ?地域 ; 属性:IMAGE_TIME ?前の日時 .
    FILTER(?前の日時 < ?日時)
  }
  ?対象物 rdfs:label ?対象物名 .
  ?地域 rdfs:label ?地域名 .
}
ORDER BY ?日時 ?対象物名`}],see:[`exists`,`date_filter`]},{id:`howto_count`,group:`数える・最新`,name:`種類・種別ごとの件数を数える`,words:`集計 多い順 内訳 グループ`,short:`GROUP BY でまとめて COUNT(*)`,examples:[{code:`SELECT ?地域名 (COUNT(*) AS ?件数)
WHERE { ?記録 a 種類:観測記録 ; 関係:地域/rdfs:label ?地域名 }
GROUP BY ?地域名
ORDER BY DESC(?件数) ?地域名`}],see:[`group_by`,`count`,`howto_zero`]},{id:`howto_zero`,group:`数える・最新`,name:`0 件の項目も含めて数える`,words:`ゼロ 0 件 すべて出す 一覧に残す`,short:`数える側を OPTIONAL に入れ、COUNT(?記録) で数える`,examples:[{code:`SELECT ?組織名 (COUNT(?対象物) AS ?所属の数)
WHERE {
  ?組織 a 種類:組織 ; rdfs:label ?組織名 .
  OPTIONAL { ?組織 関係:所属 ?対象物 }
}
GROUP BY ?組織名
ORDER BY DESC(?所属の数) ?組織名`}],notes:["`COUNT(*)` では、0 件の項目も 1 と数えられる。"],see:[`optional`,`count`]},{id:`howto_month`,group:`数える・最新`,name:`月ごと・日ごとの件数を数える`,words:`月別 日別 推移 時系列`,short:`SUBSTR(STR(?日時), 1, 7) でまとめる`,body:["日ごとは `SUBSTR(STR(?日時), 1, 10)`、年ごとは `YEAR(?日時)`。"],examples:[{code:`SELECT ?年月 (COUNT(*) AS ?件数)
WHERE { ?記録 a 種類:観測記録 ; 属性:IMAGE_TIME ?日時 }
GROUP BY (SUBSTR(STR(?日時), 1, 7) AS ?年月)
ORDER BY ?年月`,part:`GROUP BY (SUBSTR(STR(?日時), 1, 7) AS ?年月)`}],see:[`group_by`,`date_parts`]},{id:`howto_bins`,group:`数える・最新`,name:`幅ごとに数える（分布）`,words:`ヒストグラム 階級 50 m ごと`,short:`xsd:integer(FLOOR(?値 / 幅) * 幅) でまとめる`,notes:["整数と小数の混在する列では、計算した 150 と 150.0 が別のまとまりになる。`xsd:integer( )` でそろえる。"],examples:[{title:`長さを 50 m ごとに`,code:`SELECT ?以上 (COUNT(*) AS ?件数)
WHERE { ?記録 a 種類:観測記録 ; 属性:LENGTH_M ?長さ }
GROUP BY (xsd:integer(FLOOR(?長さ / 50) * 50) AS ?以上)
ORDER BY ?以上`,part:`GROUP BY (xsd:integer(FLOOR(?長さ / 50) * 50) AS ?以上)`}],see:[`round`,`if`,`casts`]},{id:`howto_latest`,group:`数える・最新`,name:`対象ごとに最新の 1 件を取り出す`,words:`最後 直近 今の状態 最新 1 件ずつ`,short:`「それより後の記録がない」もののみを残す`,examples:[{title:`対象物ごとの最後の観測`,code:`SELECT ?対象物名 ?日時 ?活動
WHERE {
  ?記録 a 種類:観測記録 ; 関係:対象物 ?対象物 ; 属性:IMAGE_TIME ?日時 ; 属性:ACTIVITY ?活動 .
  ?対象物 rdfs:label ?対象物名 .
  FILTER NOT EXISTS {
    ?後 関係:対象物 ?対象物 ; 属性:IMAGE_TIME ?後の日時 .
    FILTER(?後の日時 > ?日時)
  }
}
ORDER BY ?対象物名`}],notes:[`記録が多いと遅くなる。先に種類や期間で絞り込む。`],see:[`exists`,`min_max`,`sql_window`]},{id:`howto_recent`,group:`数える・最新`,name:`直近 30 日に絞り込む`,words:`最近 過去 何日前 今日から 期間`,short:`NOW() を日本時間に変換し、30 日を引いて文字で比較する`,examples:[{code:`SELECT ?記録 ?日時
WHERE {
  ?記録 a 種類:観測記録 ; 属性:IMAGE_TIME ?日時 .
  FILTER(STR(?日時) >= STR(ADJUST(NOW(), "PT9H"^^xsd:dayTimeDuration) - "P30D"^^xsd:dayTimeDuration))
}
ORDER BY DESC(?日時)`,part:`FILTER(STR(?日時) >= STR(ADJUST(NOW(), "PT9H"^^xsd:dayTimeDuration) - "P30D"^^xsd:dayTimeDuration))`,varies:`実行した日で変わる`}],body:["6 時間なら `PT6H`、7 日なら `P7D` に変更する。"],see:[`now`,`date_filter`]},{id:`howto_event`,group:`数える・最新`,name:`イベントの期間中の記録を探す`,words:`期間に入る 重なる 訓練 行事 紐付いていない`,short:`開始と終了を ?名前 で受け取り、FILTER で比較する`,examples:[{title:`期間中なのに、イベントに紐付いていない記録`,code:`SELECT ?イベント名 ?記録 ?日時
WHERE {
  ?イベント a 種類:イベント ; rdfs:label ?イベント名 ; 属性:START_AT ?開始 ; 属性:END_AT ?終了 .
  ?記録 a 種類:観測記録 ; 属性:IMAGE_TIME ?日時 .
  FILTER(?日時 >= ?開始 && ?日時 < ?終了)
  FILTER NOT EXISTS { ?イベント 関係:イベント ?記録 }
}
ORDER BY ?記録`}],see:[`date_filter`,`exists`]},{id:`howto_list`,group:`結果の形`,name:`1 つの欄に並べて表示する`,words:`カンマ区切り まとめる 一覧 つなげる`,short:`GROUP_CONCAT で連結する`,examples:[{title:`地域ごとの、観測された対象物`,code:`SELECT ?地域名 (GROUP_CONCAT(?対象物名; SEPARATOR="、") AS ?対象物)
WHERE {
  { SELECT DISTINCT ?地域名 ?対象物名
    WHERE { ?記録 a 種類:観測記録 ; 関係:地域/rdfs:label ?地域名 ; 関係:対象物/rdfs:label ?対象物名 }
    ORDER BY ?対象物名 }
}
GROUP BY ?地域名
ORDER BY ?地域名`}],see:[`group_concat`]},{id:`howto_graph`,group:`結果の形`,name:`結果をネットワーク図に表示する`,words:`図 可視化 線 点 グラフ`,short:`表示したい線だけを CONSTRUCT で作成し、「ネットワーク図に表示」を押す`,examples:[{title:`組織と対象物と、観測された地域`,code:`CONSTRUCT {
  ?組織 関係:所属 ?対象物 .
  ?対象物 関係:地域 ?地域 .
}
WHERE {
  ?組織 a 種類:組織 ; 関係:所属 ?対象物 .
  ?記録 a 種類:観測記録 ; 関係:対象物 ?対象物 ; 関係:地域 ?地域 .
}`}],body:[`間の観測記録を省いて、対象物と地域を直接結ぶような、記録にない線も作成可能。`,`SELECT の結果でも、記録の列があれば点として図に表示される。`],see:[`construct`]}],i=[{id:`kinds`,group:`種類`,name:`種類:（何の記録か）`,keys:[`種類:`,`A`,`RDF:TYPE`],words:`a rdf:type クラス 表 記録の種類 一覧`,short:`?記録 a 種類:観測記録 で、記録の種類を指定する`,form:`?組織 a 種類:組織`,body:["`a` は「〜は〜である」の意味。種類を指定すると、その表だけを読み込むため速くなる。"],args:[[`種類:観測記録・種類:対象物`,`判読した記録と、写っていた対象物`],[`種類:分類・種類:個体`,`分類体系と、分類の個体`],[`種類:地域・種類:カテゴリー`,`関心地域と、地域や建物のカテゴリー`],[`種類:国・種類:管理番号リスト`,`国と、地域の管理番号リスト`],[`種類:組織`,`組織`],[`種類:イベント・種類:参考情報`,`イベントと参考情報`],[`種類:撮像依頼・種類:依頼グループ・種類:撮像の範囲`,`撮像依頼と、そのグループ・出力した範囲`],[`種類:画像・種類:衛星`,`画像カタログの画像と衛星`],[`種類:AI結果`,`AI の検出結果`],[`種類:記録の確認・種類:通報・種類:不可範囲`,`ダブルチェック・通報・判読不可の範囲`],[`種類:建物・種類:開口部・種類:見通しの対象`,`建物の台帳`]],examples:[{title:`種類ごとの記録の数`,code:`SELECT ?種類 (COUNT(*) AS ?件数)
WHERE {
  VALUES ?種類 { 種類:組織 種類:地域 種類:対象物 種類:撮像依頼 }
  ?記録 a ?種類 .
}
GROUP BY ?種類
ORDER BY ?種類`}],notes:["名前を誤って入力してもエラーにならず 0 件になる。`種類:` と入力すると候補が表示される。","空白は入れない（`種類:AI結果`）。対象物には表がなく、観測記録や紐付けから参照された対象物が含まれる。"],see:[`rows`,`relations`,`err_empty`]},{id:`relations`,group:`関係`,name:`関係:（記録どうしのつながり）`,keys:[`関係:`],words:`述語 線 リンク 紐付け 外部キー 一覧`,short:`?記録 関係:対象物 ?対象物 で、つながった相手へ進む`,form:`?記録 関係:対象物 ?対象物`,body:["ネットワーク図の線と同じ名前。向きがあり、左の記録から右の記録へ進む。`関係:` の後に続ける名前は次のとおり。"],args:[[`観測記録から`,`対象物・画像・分類・個体・建物・地域・AI結果・衛星`],[`撮像依頼から`,`地域・依頼グループ・衛星・出力（撮像の範囲へ）・撮像（撮像した画像へ）・まとめ先`],[`撮像の範囲から`,`依頼・画像・衛星`],[`組織から`,`上位・国・紐付けの種類（所属・拠点 など。種類が空なら 組織）`],[`地域から`,`上位・カテゴリー・国`],[`分類・カテゴリー・依頼グループから`,`上位`],[`画像から`,`センサー（衛星へ）・画像の評価（地域へ。評価が入っていれば「評価」と評価をつないだ名前）`],[`AI結果・不可範囲から`,`画像`],[`個体から`,`分類`],[`建物から`,`用途・地域（紐付けの種類があれば、その名前）・変更を確認した画像`],[`開口部から`,`建物`],[`見通しの対象から`,`開口部・地域`],[`記録の確認から`,`確認した記録・画像・地域`],[`通報から`,`通報した記録`],[`イベントから`,`イベント（紐付けた相手へ）`],[`参考情報から`,`参考情報（紐付けた相手へ）・地域`],[`管理番号リストから`,`リスト（中の地域へ）`],[`紐付けの行から`,`元・先`]],examples:[{code:`SELECT ?イベント名 ?相手
WHERE { ?イベント a 種類:イベント ; rdfs:label ?イベント名 ; 関係:イベント ?相手 }
ORDER BY ?相手`}],notes:["使用可能な関係の名前は、画面の左の「関係」の一覧と、`関係:` と入力したときの候補で確認する。"],see:[`parent`,`org_links`,`path_inverse`,`rows`]},{id:`parent`,group:`関係`,name:`関係:上位（上の組織・地域・分類）`,keys:[`関係:上位`],words:`親 階層 上 下 ツリー`,short:`組織・地域・分類・カテゴリー・依頼グループの 1 つ上`,form:`?下 関係:上位 ?上`,body:["何段でもたどるときは `関係:上位+`、自分も含めるときは `関係:上位*`。"],examples:[{title:`上位のない組織（最も上の組織）`,code:`SELECT ?組織 ?名前
WHERE {
  ?組織 a 種類:組織 ; rdfs:label ?名前 .
  FILTER NOT EXISTS { ?組織 関係:上位 ?上 }
}
ORDER BY ?名前`}],see:[`path_plus`,`howto_below`]},{id:`org_links`,group:`関係`,name:`関係:所属・関係:拠点（組織の紐付け）`,keys:[`関係:所属`,`関係:拠点`,`関係:組織`],words:`組織 対象物 地域 紐付けの種類`,short:`組織から、紐付けた対象物・地域・観測記録などへ。名前は紐付けの種類`,body:["紐付けの種類に入力した言葉が、そのまま関係の名前になる。「所属」で紐付ければ `関係:所属`。"],examples:[{code:`SELECT ?組織名 ?拠点名
WHERE {
  ?組織 a 種類:組織 ; rdfs:label ?組織名 .
  ?組織 関係:拠点/rdfs:label ?拠点名 .
}
ORDER BY ?組織名`}],notes:["紐付けの行（`行:…`）も同じ関係を持つ。`?組織 a 種類:組織` を付けないと、件数が 2 倍になる。"],see:[`rows`,`howto_missing`]},{id:`attributes`,group:`属性`,name:`属性:（列の値）`,keys:[`属性:`],words:`列 フィールド 値 項目`,short:`属性:列の名前 で、表の列の値を取り出す`,form:`?記録 属性:ACTIVITY ?活動`,body:["名前は表の列の名前と同じで、大文字で書く。`属性:` と入力すると、表の別名付きで候補が表示される。",`数は数、日時は日時、その他は文字になる。`],examples:[{code:`SELECT ?記録 ?種別 ?活動 ?数
WHERE {
  ?記録 a 種類:観測記録 ;
        属性:KIND ?種別 ;
        属性:ACTIVITY ?活動 ;
        属性:QUANTITY ?数 .
}
ORDER BY ?記録
LIMIT 3`}],notes:[`空の列は「ない」ものとして扱われ、その記録は結果から除かれる。空の場合がある列は OPTIONAL に入れる。`,"小文字（`属性:activity`）では 0 件になる。"],see:[`optional`,`label`,`rows`]},{id:`label`,group:`属性`,name:`rdfs:label（名前）`,keys:[`RDFS:LABEL`],words:`名称 表示名 ラベル`,short:`どの種類の記録でも、画面に表示される名前を取り出す`,form:`?組織 rdfs:label ?組織名`,body:[`組織なら組織の名称、地域なら地名、対象物なら対象物の名前。列の名前を知らなくても使用可能。`],examples:[{code:`SELECT ?対象物 ?名前
WHERE { ?対象物 a 種類:対象物 ; rdfs:label ?名前 }
ORDER BY ?対象物`}],notes:[`名前のない記録は行ごと除かれる。残すときは OPTIONAL に入れる。`],see:[`attributes`,`path_seq`]},{id:`iri`,group:`記録`,name:`地域:NA-1（特定の 1 件）`,keys:[`*:`],words:`ID 指定 特定の記録 1 件 IRI`,short:`種類の名前:ID で、特定の 1 件を指定する`,form:`地域:NA-1
組織:ORG-2
観測記録:R-01`,body:[`結果の表に表示される形と同じ。結果からそのままコピーして使用可能。`,"ID に空白や「/」があるときは `%20` のように表す。結果の表に表示された形のとおりに書く。"],examples:[{code:`SELECT ?記録 ?日時
WHERE { ?記録 a 種類:観測記録 ; 関係:対象物 対象物:T-1 ; 属性:IMAGE_TIME ?日時 }
ORDER BY ?日時`,part:`対象物:T-1`}],see:[`values`,`iri_fn`]},{id:`rows`,group:`紐付けの行`,name:`関係:元・関係:先（紐付け・履歴の行）`,keys:[`行:`,`関係:元`,`関係:先`],words:`紐付けの表 履歴 詳細 行 リンク 期間`,short:`紐付けの表の 1 行ごとの列（種類・期間・メモなど）を使う`,form:`?行 a 種類:組織の紐付け ; 関係:元 ?組織 ; 関係:先 ?相手`,body:["紐付けの表の行も、1 つの記録として扱う。`関係:元` が紐付けた側、`関係:先` が相手。","可動部・承認の記録など、1 つの記録に付く詳細の行は `関係:元` のみを持つ。"],args:[[`種類:組織の紐付け・種類:イベントの紐付け・種類:参考情報の紐付け`,`紐付け`],[`種類:撮像依頼の出力履歴・種類:撮像依頼の承認の記録・種類:依頼の範囲の変更記録`,`撮像依頼の履歴`],[`種類:画像の評価・種類:観測記録の可動部`,`画像と観測記録の詳細`],[`種類:建物と地名の紐付け・種類:建物の変更記録・種類:建物の3D`,`建物の台帳の詳細`],[`種類:管理番号リストの中身`,`リストに含まれる地域`]],examples:[{title:`いつからの所属か`,code:`SELECT ?組織名 ?対象物名 ?開始
WHERE {
  ?行 a 種類:組織の紐付け ; 属性:LINK_KIND "所属" ;
      関係:元/rdfs:label ?組織名 ; 関係:先/rdfs:label ?対象物名 ; 属性:START_AT ?開始 .
}
ORDER BY ?開始 ?対象物名`}],see:[`org_links`,`attributes`]}],a=[{id:`triple`,group:`3 つ組`,name:`主語 述語 目的語 .`,keys:[`.`],words:`トリプル 3 つ組 基本 ピリオド 文`,short:`「何の、何が、何」の 3 つを空白で区切り、「 .」で終える`,form:`?記録 a 種類:観測記録 .
?記録 関係:対象物 ?対象物 .
?記録 属性:LENGTH_M ?長さ .`,args:[[`主語`,"記録（`?組織`、`組織:ORG-2`）"],[`述語`,"`a`（種類）、`関係:…`、`属性:…`、`rdfs:label`（名前）"],[`目的語`,'相手の記録か値（`?相手`、`種類:組織`、`"停泊"`、`180`）']],body:[`並べた行は、すべてに合うものだけが残る（SQL の AND に相当）。書く順は自由。`],see:[`semicolon`,`kinds`,`relations`]},{id:`semicolon`,group:`3 つ組`,name:`;（同じ主語）と ,（同じ述語）`,keys:[`;`,`,`],words:`セミコロン カンマ 続けて 省略 まとめて書く`,short:`;で同じ主語の続き、,で同じ述語の続きを書く`,form:`?記録 a 種類:観測記録 ;
      属性:ACTIVITY ?活動 ;
      関係:対象物 ?対象物 .`,examples:[{code:`SELECT ?記録 ?長さ
WHERE {
  ?記録 a 種類:観測記録 ;
        属性:ACTIVITY "航行" ;
        属性:LENGTH_M ?長さ .
}
ORDER BY ?記録`,part:`?記録 a 種類:観測記録 ;
        属性:ACTIVITY "航行" ;
        属性:LENGTH_M ?長さ .`}],see:[`triple`]},{id:`bnode`,group:`3 つ組`,name:`[ ]（名前を付けない相手）`,keys:[`[`,`]`],words:`空白ノード 角括弧 省略`,short:`結果に表示しない途中の相手を、変数なしで書く`,form:`?記録 関係:対象物 [ rdfs:label "あさひ丸" ]`,examples:[{code:`SELECT ?記録
WHERE { ?記録 a 種類:観測記録 ; 関係:対象物 [ rdfs:label "あさひ丸" ] }
ORDER BY ?記録`,part:`関係:対象物 [ rdfs:label "あさひ丸" ]`}],see:[`path_seq`]},{id:`path_seq`,group:`パス（続けてたどる）`,name:`関係:a/関係:b（続けてたどる）`,keys:[`/`],words:`プロパティパス スラッシュ 道 間を省く`,short:`/ で、間の記録を書かずに次へ進む`,form:`?記録 関係:対象物/rdfs:label ?対象物名`,examples:[{code:`SELECT ?記録 ?対象物名 ?上の分類
WHERE {
  ?記録 a 種類:観測記録 ;
        関係:対象物/rdfs:label ?対象物名 ;
        関係:分類/関係:上位/rdfs:label ?上の分類 .
}
ORDER BY ?記録
LIMIT 3`,part:`関係:対象物/rdfs:label ?対象物名`}],see:[`path_plus`,`path_inverse`]},{id:`path_plus`,group:`パス（続けてたどる）`,name:`関係:上位+・*（何段でも）`,keys:[`+`,`*`],words:`プラス アスタリスク 再帰 階層 何段 すべての下 祖先 子孫 CONNECT BY`,short:`+ は 1 段以上、* は自分も含めて何段でもたどる`,args:[[`関係:上位`,`1 段だけ（すぐ上）`],[`関係:上位+`,`1 段以上（上のすべて。自分は含まない）`],[`関係:上位*`,`0 段以上（自分も含む）`],[`関係:上位?`,`0 段か 1 段`]],body:[`SQL では WITH RECURSIVE が必要な「すべての下」を、1 行で記述可能。`],examples:[{title:`東京湾の下にあるすべての地域`,code:`SELECT ?名前
WHERE { ?下 関係:上位+ 地域:NA-1 ; rdfs:label ?名前 }
ORDER BY ?名前`,part:`?下 関係:上位+ 地域:NA-1 .`},{title:`組織ごとの、下の組織の分も合わせた所属の数`,code:`SELECT ?組織名 (COUNT(DISTINCT ?対象物) AS ?所属の数)
WHERE {
  ?組織 a 種類:組織 ; rdfs:label ?組織名 .
  ?下 関係:上位* ?組織 .
  ?下 a 種類:組織 ; 関係:所属 ?対象物 .
}
GROUP BY ?組織名
ORDER BY DESC(?所属の数)`}],notes:["「3 段まで」のような回数の指定はない。`関係:上位/関係:上位` のように段の数だけ続ける。"],see:[`path_seq`,`howto_below`,`sql_recursive`]},{id:`path_inverse`,group:`パス（続けてたどる）`,name:`^関係:対象物（逆向き）`,keys:[`^`],words:`逆 キャレット 指されている 反対`,short:`^ で関係を逆にたどる（指している側へ）`,form:`対象物:T-1 ^関係:対象物 ?記録`,body:["`?記録 関係:対象物 対象物:T-1` と同じ意味。`/` と組み合わせて、往復するパスを書くときに使う。"],examples:[{title:`あさひ丸と同じ画像に写っていた対象物`,code:`SELECT DISTINCT ?相手名
WHERE {
  対象物:T-1 ^関係:対象物/関係:画像/^関係:画像/関係:対象物 ?相手 .
  ?相手 rdfs:label ?相手名 .
  FILTER(?相手 != 対象物:T-1)
}
ORDER BY ?相手名`}],see:[`path_seq`,`howto_together`]},{id:`path_or`,group:`パス（続けてたどる）`,name:`(関係:a|関係:b)（どちらか）`,keys:[`|`],words:`縦棒 または 選ぶ 複数の関係`,short:`| で、どちらの関係でもたどる`,examples:[{code:`SELECT ?相手
WHERE { 組織:ORG-2 (関係:所属|関係:拠点) ?相手 }
ORDER BY ?相手`,part:`(関係:所属|関係:拠点)`}],notes:["`!関係:所属` は「関係:所属 以外」。属性や種類も含むため、すべての表を読み込む。"],see:[`union`,`any_relation`]},{id:`any_relation`,group:`パス（続けてたどる）`,name:`?関係（任意の関係）`,words:`述語 変数 調べる 何でも 全部 一覧`,short:`述語を変数にすると、付いている属性と関係がすべて表示される`,examples:[{title:`組織に付いている関係と相手（属性は除く）`,code:`SELECT ?関係 ?相手
WHERE {
  組織:ORG-2 ?関係 ?相手 .
  FILTER(STRSTARTS(STR(?関係), STR(関係:)))
}
ORDER BY ?関係 ?相手`}],notes:[`すべての表を読み込む。関係の名前を知るには、画面の左の「関係」の一覧を見るほうが速い。`],see:[`relations`,`describe`,`reading`]}],o=[{id:`filter`,group:`絞り込む`,name:`FILTER`,keys:[`FILTER`],words:`条件 絞る 比較 以上 以下 等しい WHERE`,short:`条件に合うものだけを残す。条件は ( ) で囲む`,form:`FILTER(?長さ >= 200)
FILTER(?a = ?b && ?c != ?d)`,args:[[`= !=`,`等しい・等しくない（<> は使用不可）`],[`< <= > >=`,`大小。数・文字・日時どうしで比較する`],[`&& || !`,`かつ・または・でない（AND・OR・NOT は使用不可）`]],body:['`属性:ACTIVITY "停泊"` のように、値を直接書けば FILTER は不要。'],examples:[{code:`SELECT ?記録 ?長さ
WHERE {
  ?記録 a 種類:観測記録 ; 属性:LENGTH_M ?長さ .
  FILTER(?長さ >= 200 || ?長さ < 20)
}
ORDER BY ?記録`,part:`FILTER(?長さ >= 200)`}],notes:['数と文字は比較不可。`FILTER(?長さ > "100")` はエラーにならず 0 件になる。',"大文字と小文字は区別する。区別しないときは `LCASE(?名前)` で比較する。"],see:[`and_or`,`text_filter`,`date_filter`,`in`]},{id:`and_or`,group:`絞り込む`,name:`&&・||・!`,keys:[`&&`,`||`,`!`,`=`,`!=`,`<`,`>`],words:`かつ または でない AND OR NOT 比較 演算子`,short:`かつ・または・でない`,form:`FILTER(条件 && 条件)
FILTER(条件 || 条件)
FILTER(!条件)`,body:[`&& は || より優先される。併用するときは ( ) で囲む。`],examples:[{code:`SELECT ?記録 ?活動 ?数
WHERE {
  ?記録 a 種類:観測記録 ; 属性:ACTIVITY ?活動 ; 属性:QUANTITY ?数 .
  FILTER((?活動 = "停泊" || ?活動 = "駐機") && ?数 >= 2)
}
ORDER BY ?記録`}],see:[`filter`,`in`]},{id:`in`,group:`絞り込む`,name:`IN・NOT IN`,keys:[`IN`,`NOT IN`],words:`どれか いずれか 含む 並び`,short:`並べた値のどれかに等しい・どれとも等しくない`,form:`FILTER(?活動 IN ("停泊", "駐機"))`,examples:[{code:`SELECT ?記録 ?活動
WHERE {
  ?記録 a 種類:観測記録 ; 属性:ACTIVITY ?活動 .
  FILTER(?活動 NOT IN ("停泊", "航行"))
}
ORDER BY ?記録`,part:`FILTER(?活動 IN ("停泊", "駐機"))`}],see:[`values`,`and_or`]},{id:`values`,group:`絞り込む`,name:`VALUES`,keys:[`VALUES`],words:`値の一覧 並び 複数 指定 表`,short:`?名前 に入る値を並べて指定する`,form:`VALUES ?港 { 地域:NA-2 地域:NA-4 }
VALUES (?港 ?区分) { (地域:NA-2 "主") (地域:NA-4 "副") }`,body:[`値は空白で区切る。記録を並べるときに便利。2 つ以上の変数を組で指定することも可能。`],examples:[{code:`SELECT ?港名 ?記録
WHERE {
  VALUES ?港 { 地域:NA-2 地域:NA-4 }
  ?港 rdfs:label ?港名 .
  ?記録 a 種類:観測記録 ; 関係:地域 ?港 .
}
ORDER BY ?港名 ?記録`,part:`VALUES ?港 { 地域:NA-2 地域:NA-4 }`}],see:[`in`]},{id:`text_filter`,group:`絞り込む`,name:`文字を含む・始まる`,words:`LIKE 部分一致 検索 あいまい 前方一致`,short:`CONTAINS・STRSTARTS・STRENDS・REGEX で絞り込む（LIKE はない）`,form:`FILTER(CONTAINS(?名前, "丸"))
FILTER(STRSTARTS(?名前, "第"))
FILTER(REGEX(?名前, "^第.*隊$"))`,examples:[{code:`SELECT ?名前
WHERE {
  ?対象物 a 種類:対象物 ; rdfs:label ?名前 .
  FILTER(CONTAINS(?名前, "丸"))
}
ORDER BY ?名前`,part:`FILTER(CONTAINS(?名前, "丸"))`}],see:[`contains`,`regex`,`sql_like`]},{id:`date_filter`,group:`絞り込む`,name:`日時で絞り込む`,keys:[`XSD:DATETIME`,`XSD:DATE`],words:`期間 日付 以降 以前 いつから いつまで xsd`,short:`"2026-12-01T00:00:00"^^xsd:dateTime と比較する`,form:`FILTER(?日時 >= "2026-12-01T00:00:00"^^xsd:dateTime)`,body:["日付と時刻の間は空白ではなく T。型（`^^xsd:dateTime`）を付けないと 0 件になる。","日付のみで比較するときは `xsd:date(?日時)` に変換する。"],examples:[{title:`12/1 から 12/9 まで`,code:`SELECT ?記録 ?日時
WHERE {
  ?記録 a 種類:観測記録 ; 属性:IMAGE_TIME ?日時 .
  FILTER(?日時 >= "2026-12-01T00:00:00"^^xsd:dateTime && ?日時 < "2026-12-10T00:00:00"^^xsd:dateTime)
}
ORDER BY ?記録`,part:`FILTER(?日時 >= "2026-12-01T00:00:00"^^xsd:dateTime && ?日時 < "2026-12-10T00:00:00"^^xsd:dateTime)`},{title:`月のみで絞り込む`,code:`SELECT ?記録
WHERE {
  ?記録 a 種類:観測記録 ; 属性:IMAGE_TIME ?日時 .
  FILTER(YEAR(?日時) = 2026 && MONTH(?日時) = 11)
}
ORDER BY ?記録`,part:`FILTER(YEAR(?日時) = 2026 && MONTH(?日時) = 11)`}],see:[`now`,`howto_recent`,`date_parts`]},{id:`optional`,group:`値がない・つながりがない`,name:`OPTIONAL`,keys:[`OPTIONAL`],words:`なくてもよい 外部結合 LEFT JOIN 空 任意`,short:`一致しなくても行を残し、その列を空にする（SQL の LEFT JOIN）`,form:`OPTIONAL { ?記録 属性:NOTE ?備考 }`,body:[`OPTIONAL の外に書いた行は、一致しなければ行ごと除かれる。値が空の場合がある属性は OPTIONAL に入れる。`],examples:[{code:`SELECT ?記録 ?備考
WHERE {
  ?記録 a 種類:観測記録 .
  OPTIONAL { ?記録 属性:NOTE ?備考 }
}
ORDER BY ?記録
LIMIT 4`,part:`OPTIONAL { ?記録 属性:NOTE ?備考 }`}],notes:[`空が混在する変数を SUM・AVG・MIN・MAX に指定すると、結果も空になる。集計する値は OPTIONAL の外に書くか、COALESCE で 0 などに置き換える。`],see:[`coalesce`,`exists`,`sum`]},{id:`exists`,group:`値がない・つながりがない`,name:`FILTER NOT EXISTS・EXISTS`,keys:[`NOT EXISTS`,`EXISTS`,`NOT`],words:`ない 存在しない 紐付いていない 漏れ 欠け 除く`,short:`つながりがないものを残す（EXISTS はあるもの）`,form:`FILTER NOT EXISTS { ?組織 関係:所属 ?対象物 }`,examples:[{title:`どの組織にも属していない対象物`,code:`SELECT ?名前
WHERE {
  ?対象物 a 種類:対象物 ; rdfs:label ?名前 .
  FILTER NOT EXISTS { ?組織 a 種類:組織 ; 関係:所属 ?対象物 }
}
ORDER BY ?名前`,part:`FILTER NOT EXISTS { ?組織 a 種類:組織 ; 関係:所属 ?対象物 }`}],see:[`minus`,`optional`,`howto_missing`]},{id:`minus`,group:`値がない・つながりがない`,name:`MINUS`,keys:[`MINUS`],words:`引く 除く 差`,short:`一致するものを除く。多くの場合は FILTER NOT EXISTS と同じ`,form:`MINUS { ?組織 関係:所属 ?対象物 }`,examples:[{code:`SELECT ?名前
WHERE {
  ?組織 a 種類:組織 ; rdfs:label ?名前 .
  MINUS { ?組織 関係:所属 ?対象物 }
}
ORDER BY ?名前`,part:`MINUS { ?組織 関係:所属 ?対象物 }`}],notes:[`外側と内側に同じ変数が 1 つもないと、何も除外しない。判断に迷うときは FILTER NOT EXISTS を使う。`],see:[`exists`]},{id:`union`,group:`合わせる`,name:`UNION`,keys:[`UNION`],words:`または どちらか 合わせる 縦に並べる`,short:`{ } と { } のどちらかに一致するものを、すべて並べる`,form:`{ … } UNION { … }`,examples:[{code:`SELECT ?区分 ?名前
WHERE {
  { ?x a 種類:組織 . BIND("組織" AS ?区分) }
  UNION
  { ?x a 種類:イベント . BIND("イベント" AS ?区分) }
  ?x rdfs:label ?名前 .
}
ORDER BY ?区分 ?名前`}],see:[`path_or`,`bind`]},{id:`bind`,group:`計算する`,name:`BIND`,keys:[`BIND`],words:`計算 式 代入 名前を付ける 列を作る`,short:`計算した値に ?名前 を付ける`,form:`BIND(式 AS ?名前)`,examples:[{code:`SELECT ?記録 ?大きさ
WHERE {
  ?記録 a 種類:観測記録 ; 属性:LENGTH_M ?長さ .
  BIND(IF(?長さ >= 200, "大型", IF(?長さ >= 100, "中型", "小型")) AS ?大きさ)
}
ORDER BY ?記録
LIMIT 4`,part:`BIND(IF(?長さ >= 200, "大型", "中小型") AS ?大きさ)`}],notes:["既に使った `?名前` への再代入は不可。新しい名前を付ける。"],see:[`if`,`select`]}],s=[{id:`sql_table`,group:`表と結合`,name:`FROM 表 → a 種類:…`,words:`テーブル 対応表 読み替え 早見表`,short:`表は 種類:、列は 属性:、結合は 関係: になる`,args:[[`FROM TBL_ORGANIZATION`,`?組織 a 種類:組織`],[`列 ORG_KIND`,`?組織 属性:ORG_KIND ?区分`],[`WHERE ACTIVITY = '停泊'`,`?記録 属性:ACTIVITY "停泊"`],[`WHERE LENGTH_M >= 200`,`属性:LENGTH_M ?長さ と FILTER(?長さ >= 200)`],[`JOIN … ON …`,`?記録 関係:地域 ?地域`],[`LEFT JOIN`,`OPTIONAL { … }`],[`COUNT(*) AS 件数`,`(COUNT(*) AS ?件数)`],[`ORDER BY 件数 DESC`,`ORDER BY DESC(?件数)`],[`IS NULL`,`FILTER(!BOUND(?名前)) か FILTER NOT EXISTS`],[`CASE WHEN`,`IF(条件, 値, 値)`],[`NVL・IFNULL`,`COALESCE`],[`LIKE '%丸%'`,`FILTER(CONTAINS(?名前, "丸"))`],[`-- コメント`,`# コメント`],[`<>・AND・OR・NOT`,`!=・&&・||・!`]],see:[`sql_join`,`sql_like`,`first`]},{id:`sql_join`,group:`表と結合`,name:`JOIN → 関係:`,words:`結合 つなぐ ON 外部キー 内部結合`,short:`結合の条件は書かず、関係: で相手へ進む`,body:["SQL の `JOIN TBL_NAMED_AREA A ON A.OBJECTID = O.NAMED_AREA_OBJECTID` は、`?記録 関係:地域 ?地域` の 1 行になる。","関係のない列どうしを結合するには、同じ `?名前` を 2 か所に書く。"],examples:[{title:`観測記録と地域の名前`,code:`SELECT ?記録 ?地域名
WHERE { ?記録 a 種類:観測記録 ; 関係:地域/rdfs:label ?地域名 }
ORDER BY ?記録
LIMIT 3`},{title:`同じ画像の ID を持つ、異なる記録の組`,code:`SELECT ?記録1 ?記録2 ?画像ID
WHERE {
  ?記録1 a 種類:観測記録 ; 属性:IMAGE_ID ?画像ID .
  ?記録2 a 種類:観測記録 ; 属性:IMAGE_ID ?画像ID .
  FILTER(STR(?記録1) < STR(?記録2))
}
ORDER BY ?記録1 ?記録2`}],see:[`relations`,`optional`,`sql_table`]},{id:`sql_like`,group:`条件`,name:`LIKE → CONTAINS・REGEX`,keys:[`LIKE`],words:`あいまい検索 部分一致 ワイルドカード %`,short:`% と _ はない。含む・始まる・終わるの関数で書く`,args:[[`LIKE '%丸%'`,`CONTAINS(?名前, "丸")`],[`LIKE '第%'`,`STRSTARTS(?名前, "第")`],[`LIKE '%隊'`,`STRENDS(?名前, "隊")`],[`LIKE '第_船隊'`,`REGEX(?名前, "^第.船隊$")`]],examples:[{code:`SELECT ?名前
WHERE {
  ?組織 a 種類:組織 ; rdfs:label ?名前 .
  FILTER(REGEX(?名前, "^第.船隊$"))
}
ORDER BY ?名前`,part:`FILTER(CONTAINS(?名前, "丸"))`}],see:[`contains`,`regex`]},{id:`sql_words`,group:`条件`,name:`AND・OR・BETWEEN・CASE・IS NULL`,keys:[`AND`,`OR`,`BETWEEN`,`CASE`,`IS`,`NULL`,`JOIN`,`ON`,`WHEN`],words:`使えない語 演算子 SQL の語`,short:`SQL の語は使用不可。記号と関数で書く`,args:[[`AND・OR・NOT`,`&&・||・!`],[`BETWEEN 100 AND 200`,`?長さ >= 100 && ?長さ <= 200`],[`CASE WHEN … THEN … ELSE … END`,`IF(条件, 値, 値)`],[`IS NULL・IS NOT NULL`,`!BOUND(?名前)・BOUND(?名前)`],[`JOIN … ON`,`関係: か、同じ ?名前`]],examples:[{title:`長さ 100〜200 m`,code:`SELECT ?記録 ?長さ
WHERE {
  ?記録 a 種類:観測記録 ; 属性:LENGTH_M ?長さ .
  FILTER(?長さ >= 100 && ?長さ <= 200)
}
ORDER BY ?長さ ?記録`,part:`FILTER(?長さ >= 100 && ?長さ <= 200)`}],see:[`and_or`,`if`,`bound`]},{id:`sql_recursive`,group:`その他`,name:`WITH RECURSIVE → 関係:上位+`,keys:[`WITH`,`RECURSIVE`],words:`再帰 階層 CONNECT BY START WITH`,short:`階層をたどる WITH RECURSIVE は、+ か * の 1 文字で記述可能`,body:["WITH に相当する書き方はない。途中の結果に名前を付けるときは、副問い合わせを `{ SELECT … }` で書く。"],examples:[{title:`整備班より上のすべての組織`,code:`SELECT ?名前
WHERE { 組織:ORG-4 関係:上位+/rdfs:label ?名前 }
ORDER BY ?名前`,part:`関係:上位+`}],see:[`path_plus`,`subquery`]},{id:`sql_window`,group:`その他`,name:`OVER（順位・移動平均・累計）`,keys:[`OVER`,`ROW_NUMBER`,`RANK`,`LAG`,`LEAD`],words:`ウィンドウ関数 前の行 順位 累計`,short:`相当する書き方なし。SQL で書く`,body:[`最新の 1 件のみなら SPARQL でも記述可能。順位・前の行との差・累計は、SPARQL の結果をダッシュボードのデータにして、SQL で計算する。`],see:[`howto_latest`,`board`,`which`]}],c=[{id:`first`,group:`基本`,name:`SPARQL の基本の形`,keys:[`WHERE`],words:`入門 初めて 書き始め`,short:`WHERE { } に「主語 述語 目的語 .」を並べ、一致するものを ?名前 で受け取る`,form:`SELECT ?変数 …
WHERE {
  主語 述語 目的語 .
  主語 述語 目的語 .
}
ORDER BY ?変数
LIMIT 行数`,body:[`SQL が表の行を集めるのに対し、SPARQL は**記録どうしのつながり**をたどる。表の結合を書かずに、何段でもたどることが可能。`,"1 行を「組織の 所属の 相手」のように、主語・述語・目的語の 3 つで書く。不明な部分を `?名前` にすると、一致する値がすべて入る。","同じ `?名前` は、どの行でも同じものを指す。これが SQL の結合に相当する。",`実行は Ctrl+Enter。読み取り専用のため、どんな文を試しても記録は変わらない。`],examples:[{code:`SELECT ?組織名 ?対象物名
WHERE {
  ?組織 a 種類:組織 .
  ?組織 rdfs:label ?組織名 .
  ?組織 関係:所属 ?対象物 .
  ?対象物 rdfs:label ?対象物名 .
}
ORDER BY ?組織名 ?対象物名`}],see:[`triple`,`kinds`,`relations`,`attributes`,`sql_table`]},{id:`which`,group:`基本`,name:`SQL と SPARQL の使い分け`,words:`違い どちら 選ぶ 比較`,short:`数を集計するなら SQL、つながりを何段もたどるなら SPARQL`,args:[[`SPARQL が向く`,`組織の下の組織、その所属、その観測記録…と何段もたどる。つながりがないものを探す。間にあるものを探す`],[`SQL が向く`,`期間ごとの集計、割合、移動平均、位置（AOI）での絞り込み、日時の差の平均`]],body:[`どちらも同じ記録を読む。結果の表・グラフ・地図・ダッシュボードの使い方も同じ。`],notes:[`DAYS_BETWEEN・IN_AOI・SAT_POINT など MIKAGE の関数は SQL 専用。`,`形状（SHAPE）は SPARQL では読み込まない。地図に表示するときは、地域のつながりを列に含める。`],see:[`sql_table`,`board`]},{id:`values_text`,group:`基本`,name:`値の書き方`,keys:[`^^`,`TRUE`,`FALSE`],words:`引用符 文字列 リテラル 数 日時 型 xsd`,short:`文字は " か ' で囲み、数はそのまま、日時は型を付ける`,args:[[`文字`,`"停泊"、'停泊' のどちらでもよい。中の " は \\" と書く`],[`数`,`180、9.5、-3`],[`日時`,`"2026-12-26T09:30:00"^^xsd:dateTime（日付と時刻の間は T）`],[`日付`,`"2026-12-26"^^xsd:date`],[`期間の長さ`,`"P30D"^^xsd:dayTimeDuration（30 日）、"PT6H"^^xsd:dayTimeDuration（6 時間）`],[`正しい・正しくない`,`true、false`]],examples:[{code:`SELECT ?記録 ?長さ
WHERE {
  ?記録 a 種類:観測記録 ; 属性:ACTIVITY "停泊" ; 属性:LENGTH_M ?長さ .
  FILTER(?長さ >= 190)
}
ORDER BY ?記録`}],notes:["小数は `属性:LENGTH_M 165.5` のように直接書いても一致しない。`FILTER(?長さ = 165.5)` で比較する。"],see:[`date_filter`,`filter`]},{id:`variable`,group:`基本`,name:`?名前（変数）`,keys:[`?`],words:`変数 はてな 受け取る 日本語`,short:`一致する値を受け取る変数。日本語の名前も使用可能`,body:["`?組織`・`?件数` のように書く。結果の列の名前になる。空白と記号は使用不可。","SELECT に書いた `?名前` が WHERE { } のどこにもないと、エラーにならず列がすべて空になる。入力誤りに注意する。"],see:[`select`,`err_empty`]},{id:`comment`,group:`基本`,name:`#（コメント）`,keys:[`#`],words:`メモ 注釈 覚え書き`,short:`# から行の終わりまでは実行しない`,body:["文の先頭のコメントは「履歴」の題名になる。SQL の `--` は使用不可。"],examples:[{code:`# 組織の一覧
SELECT ?名前
WHERE { ?組織 a 種類:組織 ; rdfs:label ?名前 }  # 名前だけ
ORDER BY ?名前`}]},{id:`parameter`,group:`基本`,name:`:名前（実行時に入力する値）は使用不可`,words:`パラメーター 共通の条件 コロン 変数`,short:`SPARQL には、SQL の :名前 に相当する書き方がない`,body:[`値は文に直接書く。ダッシュボードの共通の条件で絞り込むときは、SPARQL の結果をデータにして、パネルを SQL で書く。`],see:[`board`,`values`]},{id:`board`,group:`基本`,name:`ダッシュボードで使う`,words:`パネル データ 連動 地図 グラフ`,short:`問いの言語を SPARQL にすると、パネル・データ・レイヤーで使用可能`,body:["数・日時は、表やグラフでそのまま数・日時として扱う。記録は `観測記録:R-01` の形の文字になる。","選択の連動には、記録の ID のみの列があると扱いやすい。`属性:OBS_ID` のように ID の列を SELECT に含める。",`データの問いを SPARQL で書くと、そのデータを元にしたパネルは SQL で集計可能。`],notes:[`パネルに表示可能なのは SELECT と ASK のみ。CONSTRUCT・DESCRIBE は「SQL・地図」の画面で使う。`,`:名前 と、地図の範囲での絞り込みは SPARQL には適用されない。`],see:[`parameter`,`which`]},{id:`reading`,group:`基本`,name:`読み込む表と速さ`,words:`遅い 重い 読み込み計画 上限 件数 サーバー`,short:`文に含まれる 種類: 関係: 属性: の名前から、必要な表だけを読み込む`,body:[`どの表を何行読み込むかは「読み込み計画」で確認する。1 つの表から読み込む行数には上限がある（標準は 100,000 行）。`,`FILTER の条件はサーバーへ送らず、読み込んだ後に絞り込む。行数の多い表は、「SQL」の表の一覧にある「読み込み条件」で先に絞り込む。SPARQL にも同じ条件が適用される。`],notes:["述語を `?関係` のように変数にした文と DESCRIBE は、すべての表のすべての列を読み込む。記録の多い環境では時間がかかる。"],see:[`any_relation`,`describe`,`err_limit`]},{id:`sample`,group:`見本のデータ`,name:`例で使う見本の記録`,words:`サンプル 見本`,short:`このリファレンスの例の結果は、小さな見本の記録で計算したもの`,body:["例の文は実際の記録でもそのまま実行可能。結果は実際のデータに応じて変わる。`組織:ORG-2` のような ID は、実際の記録の ID に書き換える。見本の内容は次のとおり。"],examples:[{title:`観測記録と対象物・地域`,code:`SELECT ?記録 ?対象物名 ?活動 ?地域名
WHERE {
  ?記録 a 種類:観測記録 ; 関係:対象物/rdfs:label ?対象物名 ; 属性:ACTIVITY ?活動 .
  OPTIONAL { ?記録 関係:地域/rdfs:label ?地域名 }
}
ORDER BY ?記録`},{title:`組織の上下`,code:`SELECT ?組織 ?名前 ?上位名
WHERE {
  ?組織 a 種類:組織 ; rdfs:label ?名前 .
  OPTIONAL { ?組織 関係:上位/rdfs:label ?上位名 }
}
ORDER BY ?組織`},{title:`組織の紐付け`,code:`SELECT ?組織名 ?紐付け ?相手
WHERE {
  ?行 a 種類:組織の紐付け ; 関係:元/rdfs:label ?組織名 ; 関係:先 ?相手 ; 属性:LINK_KIND ?紐付け .
}
ORDER BY ?組織名 ?相手`},{title:`地域の上下`,code:`SELECT ?地域 ?名前 ?上位
WHERE {
  ?地域 a 種類:地域 ; rdfs:label ?名前 .
  OPTIONAL { ?地域 関係:上位 ?上位 }
}
ORDER BY ?地域`},{title:`撮像依頼と撮像した画像`,code:`SELECT ?依頼 ?名前 ?画像
WHERE {
  ?依頼 a 種類:撮像依頼 ; rdfs:label ?名前 .
  OPTIONAL { ?依頼 関係:撮像 ?画像 }
}
ORDER BY ?依頼 ?画像`}]}],l=[{id:`select`,group:`文の形`,name:`SELECT`,keys:[`SELECT`,`AS`],words:`列 出す 取り出す 名前を付ける 別名`,short:`結果の列にする ?名前 を選択する`,form:`SELECT ?名前 ?名前 …
SELECT (式 AS ?名前) …
SELECT *`,body:[`列は空白で区切る。SQL のように「,」を書くとエラーになる。`,"計算や集計は `(COUNT(*) AS ?件数)` のように、括弧の中で AS と名前を付ける。"],examples:[{code:`SELECT ?記録 ?長さ (ROUND(?長さ * 32.8) / 10 AS ?フィート)
WHERE { ?記録 a 種類:観測記録 ; 属性:LENGTH_M ?長さ }
ORDER BY DESC(?長さ)
LIMIT 3`}],notes:["`SELECT *` は WHERE { } のすべての変数を返すが、列の順は不定。"],see:[`variable`,`distinct`,`count`]},{id:`distinct`,group:`文の形`,name:`SELECT DISTINCT`,keys:[`DISTINCT`,`REDUCED`],words:`重複 除く 種類 一意 ユニーク`,short:`同じ行を 1 つにまとめる`,body:[`つながりを何段もたどると、経路の数だけ同じ行が重複する。DISTINCT で 1 つにする。`,"数えるときは `COUNT(DISTINCT ?対象物)`。"],examples:[{code:`SELECT DISTINCT ?種別
WHERE { ?記録 a 種類:観測記録 ; 属性:KIND ?種別 }
ORDER BY ?種別`}],notes:[`REDUCED は、重複をまとめるかどうかを処理系に任せる書き方。結果が一定しないため、DISTINCT を使う。`],see:[`count`]},{id:`ask`,group:`文の形`,name:`ASK`,keys:[`ASK`],words:`あるか 有無 はい いいえ 存在`,short:`一致するものがあれば「はい」、なければ「いいえ」`,form:`ASK { … }`,examples:[{code:`ASK { 組織:ORG-2 関係:所属 対象物:T-1 }`}],see:[`exists`]},{id:`construct`,group:`文の形`,name:`CONSTRUCT`,keys:[`CONSTRUCT`],words:`図 ネットワーク図 グラフ 作る 線 Turtle`,short:`結果をつながりの形で作成し、ネットワーク図に表示する`,form:`CONSTRUCT { 作成する 3 つ組 } WHERE { … }`,body:[`結果の「ネットワーク図に表示」で、関係の名前の付いた線の図になる。「Turtle で保存」で他のソフトへの受け渡しが可能。`],examples:[{code:`CONSTRUCT { ?下 関係:上位 ?上 }
WHERE { ?下 a 種類:組織 ; 関係:上位 ?上 }`}],notes:[`ダッシュボードのパネルには表示不可。`],see:[`describe`,`howto_graph`]},{id:`describe`,group:`文の形`,name:`DESCRIBE`,keys:[`DESCRIBE`],words:`詳細 すべて 属性 記録の中身`,short:`1 つの記録の属性と関係をすべて表示する`,form:`DESCRIBE 記録`,examples:[{code:`DESCRIBE 組織:ORG-4`}],notes:[`すべての表を読み込むため、記録の多い環境では時間がかかる。`],see:[`any_relation`,`reading`]},{id:`group_by`,group:`まとめる`,name:`GROUP BY`,keys:[`GROUP BY`],words:`集計 まとめる ごと 別`,short:`?名前 の値ごとにまとめ、COUNT などで集計する`,form:`GROUP BY ?名前 …
GROUP BY (式 AS ?名前)`,body:["SELECT に指定可能なのは、GROUP BY に書いた `?名前` と、COUNT などの集計のみ。"],examples:[{title:`種別ごとの件数`,code:`SELECT ?種別 (COUNT(*) AS ?件数)
WHERE { ?記録 a 種類:観測記録 ; 属性:KIND ?種別 }
GROUP BY ?種別
ORDER BY DESC(?件数) ?種別`},{title:`計算した値でまとめる`,code:`SELECT ?年月 (COUNT(*) AS ?件数)
WHERE { ?記録 a 種類:観測記録 ; 属性:IMAGE_TIME ?日時 }
GROUP BY (SUBSTR(STR(?日時), 1, 7) AS ?年月)
ORDER BY ?年月`}],see:[`count`,`having`,`err_group`]},{id:`having`,group:`まとめる`,name:`HAVING`,keys:[`HAVING`],words:`まとめた後 集計の条件 以上`,short:`まとめた後の値で絞り込む`,form:`HAVING(条件)`,examples:[{code:`SELECT ?種別 (COUNT(*) AS ?件数)
WHERE { ?記録 a 種類:観測記録 ; 属性:KIND ?種別 }
GROUP BY ?種別
HAVING(COUNT(*) >= 2)
ORDER BY DESC(?件数) ?種別`}],see:[`group_by`,`filter`]},{id:`order_by`,group:`並べる`,name:`ORDER BY`,keys:[`ORDER BY`,`ASC`,`DESC`],words:`並べ替え 順 昇順 降順 大きい順`,short:`並び順。大きい順は DESC(?名前)`,form:`ORDER BY ?名前 …
ORDER BY DESC(?名前) ?名前`,body:["SQL の `ORDER BY 件数 DESC` とは順が逆で、DESC を先に書き、括弧で囲む。",`ORDER BY がないと、行の順は不定。`],examples:[{code:`SELECT ?記録 ?長さ
WHERE { ?記録 a 種類:観測記録 ; 属性:LENGTH_M ?長さ }
ORDER BY DESC(?長さ)
LIMIT 3`,part:`ORDER BY DESC(?長さ)`}],see:[`limit`]},{id:`limit`,group:`並べる`,name:`LIMIT・OFFSET`,keys:[`LIMIT`,`OFFSET`],words:`上位 件数 先頭 飛ばす`,short:`LIMIT は取得する行数、OFFSET は読み飛ばす行数`,examples:[{code:`SELECT ?名前
WHERE { ?地域 a 種類:地域 ; rdfs:label ?名前 }
ORDER BY ?名前
LIMIT 2 OFFSET 1`,part:`LIMIT 10`}],see:[`order_by`]},{id:`subquery`,group:`組み合わせる`,name:`副問い合わせ`,words:`サブクエリ 入れ子 中の SELECT 先に集計`,short:`{ SELECT … } を内側に書き、先に集計してから外側で結合する`,form:`WHERE {
  { SELECT ?名前 (COUNT(*) AS ?件数) WHERE { … } GROUP BY ?名前 }
  ?名前 …
}`,body:["内側の SELECT が先に実行され、SELECT に書いた変数だけを外側で参照可能。内側の `{ }` は省略不可。"],examples:[{title:`記録の多い対象物 2 つと、その名前`,code:`SELECT ?名前 ?件数
WHERE {
  { SELECT ?対象物 (COUNT(*) AS ?件数)
    WHERE { ?記録 a 種類:観測記録 ; 関係:対象物 ?対象物 }
    GROUP BY ?対象物 ORDER BY DESC(?件数) ?対象物 LIMIT 2 }
  ?対象物 rdfs:label ?名前 .
}
ORDER BY DESC(?件数) ?名前`}],see:[`howto_latest`,`group_concat`]},{id:`prefix`,group:`その他`,name:`PREFIX`,keys:[`PREFIX`,`BASE`],words:`接頭辞 名前空間 宣言`,short:`名前の先頭に付ける接頭辞の宣言。通常は不要`,body:["`種類:` `関係:` `属性:` `行:`、`地域:` など種類ごとの名前、`rdf:` `rdfs:` `xsd:` は、宣言なしで使用可能。","独自の接頭辞は `PREFIX 組: <urn:mikage:組織:>` のように文の先頭で宣言する。"],see:[`iri`,`err_prefix`]},{id:`graph`,group:`その他`,name:`GRAPH・FROM・SERVICE は使用不可`,keys:[`GRAPH`,`SERVICE`,`FROM`],words:`名前付きグラフ 外部 データセット`,short:`記録はすべて 1 つのまとまりにあり、外部のサーバーへの問い合わせは不可`,body:["SQL の FROM のように表を指定する必要はない。`FROM` や `GRAPH` を書くと、エラーにならず結果が 0 件になる。",`SERVICE（外部のサーバーへの問い合わせ）は使用不可。`],see:[`sql_table`,`err_empty`]}],u=(e,t)=>t.map(t=>({...t,chapter:e})),d=[...u(`start`,c),...u(`howto`,r),...u(`statement`,l),...u(`path`,a),...u(`condition`,o),...u(`function`,n),...u(`names`,i),...u(`sqldiff`,s),...u(`error`,e)];export{d as t};