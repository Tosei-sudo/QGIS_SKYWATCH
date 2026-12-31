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
ORDER BY DESC(?件数) ?名前`}],see:[`howto_latest`,`group_concat`]},{id:`prefix`,group:`その他`,name:`PREFIX`,keys:[`PREFIX`,`BASE`],words:`接頭辞 名前空間 宣言`,short:`名前の先頭に付ける接頭辞の宣言。通常は不要`,body:["`種類:` `関係:` `属性:` `行:`、`地域:` など種類ごとの名前、`rdf:` `rdfs:` `xsd:` は、宣言なしで使用可能。","独自の接頭辞は `PREFIX 組: <urn:mikage:組織:>` のように文の先頭で宣言する。"],see:[`iri`,`err_prefix`]},{id:`graph`,group:`その他`,name:`GRAPH・FROM・SERVICE は使用不可`,keys:[`GRAPH`,`SERVICE`,`FROM`],words:`名前付きグラフ 外部 データセット`,short:`記録はすべて 1 つのまとまりにあり、外部のサーバーへの問い合わせは不可`,body:["SQL の FROM のように表を指定する必要はない。`FROM` や `GRAPH` を書くと、エラーにならず結果が 0 件になる。",`SERVICE（外部のサーバーへの問い合わせ）は使用不可。`],see:[`sql_table`,`err_empty`]}],u=(e,t)=>t.map(t=>({...t,chapter:e})),d=[...u(`start`,c),...u(`howto`,r),...u(`statement`,l),...u(`path`,a),...u(`condition`,o),...u(`function`,n),...u(`names`,i),...u(`sqldiff`,s),...u(`error`,e)],f=[{id:`board_data`,group:`データとパネル`,name:`データの名前を表として使う`,words:`データ パネル 表の名前 連動の元`,short:`「データ…」で付けた名前を、パネルの SQL の FROM に書く`,form:`SELECT 列, COUNT(*) AS 件数
FROM データの名前
GROUP BY 1`,body:[`**データの SQL** は「記録 1 件が 1 行」になるように書く。集計はしない。開いたときと更新のときにサーバーから読み込む。`,`**パネルの SQL** は、そのデータの名前を表として集計する。サーバーに問い合わせないため速い。`,`同じデータから作ったパネルどうしは、1 つを選択すると他も絞り込まれる。`],examples:[{title:`データ「観測記録」の SQL`,code:`SELECT OBS_ID, IMAGE_ID, KIND, ACTIVITY, QUANTITY, IMAGE_TIME, SHAPE
FROM TBL_OBSERVATION
WHERE DELETED_AT IS NULL
LIMIT 2`},{title:`パネルの SQL`,code:`SELECT KIND AS 種別, COUNT(*) AS 件数
FROM 観測記録
GROUP BY 1
ORDER BY 2 DESC`}],see:[`board_link`,`board_period`,`tables`]},{id:`board_link`,group:`データとパネル`,name:`選択の連動に使う列`,words:`絞り込み クリック 押して 連動しない つなぐ列`,short:`データと同じ名前の列を結果に残すと、選択が連動する`,body:["SQL で作ったパネルは、結果の列のうちデータと同じ名前の列で連動する。`KIND AS 種別` と名前を変えた列は連動しない。","見出しのみを変更するときは、データの SQL で `KIND AS 種別` と付け、パネルでは `種別` を使う。"],examples:[{code:`SELECT KIND, COUNT(*) AS 件数
FROM 観測記録
GROUP BY KIND`}],see:[`board_data`,`as`]},{id:`board_shape`,group:`データとパネル`,name:`地図に表示する列（SHAPE）`,keys:[`SHAPE`],words:`地図 位置 形状 ポイント 緯度経度 WKT`,short:`形状の列を SHAPE の名前で結果に残す`,body:["`SELECT *` でも形状が入る（ダッシュボードでは、地図のパネルと「データ…」のみ）。","経度と緯度の列しかない表は、`'POINT (' || 経度 || ' ' || 緯度 || ')' AS SHAPE` と書く。経度が先。"],examples:[{code:`SELECT KIND, SHAPE
FROM TBL_OBSERVATION
LIMIT 2`},{title:`経度・緯度から作る`,code:`SELECT 'POINT (' || 139.66 || ' ' || 35.29 || ')' AS SHAPE`,part:`'POINT (' || 経度 || ' ' || 緯度 || ')' AS SHAPE`}],see:[`st_intersects`,`sat_point`,`in_aoi`]},{id:`board_parameter`,group:`条件`,name:`:名前（共通の条件）が空のときは「すべて」にする`,words:`パラメーター 絞り込み 指定なし 全部 条件のパネル`,short:`(:種別 = '' OR KIND = :種別) と書く`,form:`WHERE (:名前 = '' OR 列 = :名前)`,body:["SQL に `:名前` と書くと、ダッシュボードの上に入力欄が表示される。空のときの値は ''（空の文字）になる。","日付の範囲は `(:開始 = '' OR IMAGE_TIME >= :開始)` のように 2 つに分けて書く。"],examples:[{title:`:種別 が空`,code:`SELECT KIND, COUNT(*) AS 件数
FROM TBL_OBSERVATION
WHERE (:種別 = '' OR KIND = :種別)
GROUP BY KIND`,part:`(:種別 = '' OR KIND = :種別)`,values:{種別:``}},{title:`:種別 が「船舶 > タンカー」`,code:`SELECT KIND, COUNT(*) AS 件数
FROM TBL_OBSERVATION
WHERE (:種別 = '' OR KIND = :種別)
GROUP BY KIND`,part:`(:種別 = '' OR KIND = :種別)`,values:{種別:`船舶 > タンカー`}}],see:[`parameter`,`board_aoi`]},{id:`board_aoi`,group:`条件`,name:`:AOI で地域を選択可能にする`,words:`関心地域 選択 地域の条件`,short:`IN_AOI(SHAPE, :AOI) と書く。空ならすべて`,examples:[{title:`:AOI が「横須賀港」`,code:`SELECT KIND, COUNT(*) AS 件数
FROM TBL_OBSERVATION
WHERE IN_AOI(SHAPE, :AOI)
GROUP BY KIND`,part:`IN_AOI(SHAPE, :AOI)`,values:{AOI:`横須賀港`}}],see:[`in_aoi`,`board_parameter`]},{id:`board_metric`,group:`指標`,name:`指標(名前)`,keys:[`指標`],words:`計算した指標 共通の指標 KPI 定義 率`,short:`「指標…」で定義した式を、名前で使う`,form:`指標(名前)
指標("空白のある 名前")`,body:[`式を 1 か所で定義し、すべてのパネルで同じ定義を使う。式を変更すると、使用中のすべてのパネルに反映される。`,`実行時に、括弧で囲んだ式に置き換わる。`],examples:[{title:`指標「停泊率」の式: COUNT(*) FILTER (WHERE ACTIVITY = '停泊') * 100.0 / COUNT(*)`,code:`SELECT KIND, ROUND(指標(停泊率), 1) AS 停泊率
FROM 観測記録
WHERE KIND LIKE '船舶%'
GROUP BY KIND`,part:`指標(停泊率)`,metrics:{停泊率:`COUNT(*) FILTER (WHERE ACTIVITY = '停泊') * 100.0 / COUNT(*)`}}],notes:[`「SQL・地図」の画面では使用不可。「SQL で開いて編集」では、式に置き換えた SQL が開く。`],see:[`howto_rate`,`divide`]},{id:`board_period`,group:`期間と時刻`,name:`期間の切り替えと「期間の列」`,words:`期間 上の欄 日付で絞る 今月 直近`,short:`期間はデータの日時の列で自動で絞り込む。SQL には書かない`,body:[`上の欄の期間は、「データ…」の「期間の列」で指定した日時の列に適用される。SQL に期間の条件は不要。`,`期間の列を指定したデータは、選択した期間の行だけをサーバーから読み込む。「自動」のときは全件を読み込むため、行数の多い表では列を指定する。`,`前の期間とも比較する集計を SQL で書くときは、「期間で絞り込まない」を選択し、SQL の中に条件を書く。`],see:[`howto_two_periods`,`board_data`,`err_limit`]},{id:`board_clock`,group:`期間と時刻`,name:`NOW() と「ページの時刻」`,words:`時刻 今 連動 再生 時計`,short:`時刻に連動するパネルでは、NOW() がページの時刻になる`,body:[`NOW()、日時を省いた SAT_ の関数、日時を省いた CLOUD_COVER が、上の欄の「ページの時刻」に合わせて変わる。`,"`DATE('now')` は連動しない。NOW() を使う。"],see:[`now`,`sat_point`,`cloud_cover`]}],p=[{id:`compare`,group:`比較`,name:`= <> < <= > >=`,keys:[`=`,`<>`,`<`,`>`,`!=`],words:`等しい 以上 以下 未満 より大きい 比較 等しくない ノットイコール`,short:`2 つの値を比較する`,args:[[`= `,`等しい`],[`<> !=`,`等しくない`],[`< <=`,`未満・以下`],[`> >=`,`超える・以上`]],examples:[{code:`SELECT OBS_ID, KIND, LENGTH_M
FROM TBL_OBSERVATION
WHERE LENGTH_M >= 180 AND ACTIVITY <> '航行'`,part:`LENGTH_M >= 180`}],notes:["空の値（NULL）は、どの比較でも一致しない。`ACTIVITY <> '航行'` は ACTIVITY が空の行を含まない。含めるなら `COALESCE(ACTIVITY, '') <> '航行'`。",`文字どうしは大文字と小文字を区別する。`],see:[`is_null`,`between`,`and_or`]},{id:`and_or`,group:`比較`,name:`AND・OR・NOT`,keys:[`AND`,`OR`,`NOT`],words:`かつ または でない 複数の条件`,short:`条件を組み合わせる`,form:`条件 AND 条件
(条件 OR 条件) AND 条件
NOT 条件`,body:[`AND は OR より優先される。併用するときは OR を括弧で囲む。`],examples:[{code:`SELECT OBS_ID, KIND, ACTIVITY
FROM TBL_OBSERVATION
WHERE (ACTIVITY = '停泊' OR ACTIVITY = '航行')
  AND KIND = '船舶 > タンカー'`,part:`AND ()`}],see:[`in`,`compare`]},{id:`in`,group:`比較`,name:`IN（並びのどれか）`,keys:[`IN`,`NOT IN`],words:`いずれか どれか 含まれる 複数の値`,short:`並べた値のどれかに等しい`,form:`列 IN (値, 値, …)
列 NOT IN (値, …)
列 IN (SELECT 列 FROM 表)`,examples:[{code:`SELECT OBS_ID, KIND
FROM TBL_OBSERVATION
WHERE KIND IN ('船舶 > タンカー', '航空機 > 輸送機')`,part:`KIND IN ('船舶 > タンカー', '航空機 > 輸送機')`}],notes:["`NOT IN (SELECT …)` は、中の結果に NULL が 1 つでもあると 0 件になる。NOT EXISTS を使う。"],see:[`howto_missing`,`exists`,`and_or`]},{id:`between`,group:`比較`,name:`BETWEEN（範囲）`,keys:[`BETWEEN`],words:`範囲 から まで 期間`,short:`下限と上限の間にある（両端を含む）`,form:`列 BETWEEN 下限 AND 上限`,examples:[{code:`SELECT OBS_ID, LENGTH_M
FROM TBL_OBSERVATION
WHERE LENGTH_M BETWEEN 150 AND 190`,part:`LENGTH_M BETWEEN 150 AND 190`}],notes:["日時の列に `BETWEEN '2026-12-01' AND '2026-12-20'` と書くと、12/20 の 0 時より後は含まれない。期間は `>=` と `<` で書く。"],see:[`howto_between`,`compare`]},{id:`like`,group:`比較`,name:`LIKE（文字の一部）`,keys:[`LIKE`,`ESCAPE`],words:`含む 部分一致 前方一致 後方一致 あいまい ワイルドカード 始まる 終わる`,short:`文字の一部が一致するかを調べる`,form:`列 LIKE '%文字%'`,args:[[`%`,`任意の文字数（0 文字も含む）`],[`_`,`1 文字`],[`ESCAPE`,`% や _ そのものを検索するときの指定。LIKE '%50\\%%' ESCAPE '\\'`]],examples:[{title:`「船舶」で始まる`,code:`SELECT DISTINCT KIND
FROM TBL_OBSERVATION
WHERE KIND LIKE '船舶%'`,part:`KIND LIKE '船舶%'`},{title:`「岸壁」を含む`,code:`SELECT OBS_ID, NOTE
FROM TBL_OBSERVATION
WHERE NOTE LIKE '%岸壁%'`,part:`NOTE LIKE '%岸壁%'`}],notes:[`半角の英字は大文字と小文字を区別しない（Oracle は区別する）。`],see:[`glob`,`instr`,`howto_contains`]},{id:`glob`,group:`比較`,name:`GLOB（文字の種類で照合）`,keys:[`GLOB`],words:`正規表現 パターン 数字だけ REGEXP_LIKE`,short:`* ? [0-9] の形で照合する。正規表現の代わり`,form:`列 GLOB 'パターン'`,args:[[`*`,`任意の文字数`],[`?`,`1 文字`],[`[0-9] [A-Z]`,`その範囲の 1 文字`],[`[^0-9]`,`その範囲以外の 1 文字`]],examples:[{title:`「IMG-」の後が数字 1 桁`,code:`SELECT DISTINCT IMAGE_ID
FROM TBL_OBSERVATION
WHERE IMAGE_ID GLOB 'IMG-[0-9]'
LIMIT 3`,part:`IMAGE_ID GLOB 'IMG-[0-9]*'`}],notes:[`大文字と小文字を区別する。正規表現（REGEXP）は使用不可。`],see:[`like`,`ora_regexp`]},{id:`is_null`,group:`空の値`,name:`IS NULL・IS NOT NULL`,keys:[`IS NULL`,`IS`,`NULL`,`IS NOT NULL`],words:`空 未入力 値なし ヌル`,short:`値が空かどうかを調べる`,form:`列 IS NULL
列 IS NOT NULL`,body:["NULL は「値がない」ことを表す。`= NULL` と書くと、常に一致しない。","空の文字 '' は NULL とは別の値。両方を空とみなすなら `COALESCE(列, '') = ''`。"],examples:[{code:`SELECT OBS_ID, KIND
FROM TBL_OBSERVATION
WHERE LENGTH_M IS NULL`,part:`LENGTH_M IS NULL`}],see:[`coalesce`,`nullif`,`compare`,`ora_empty`]},{id:`plus`,group:`計算`,name:`+ - * / %（計算）`,keys:[`+`,`-`,`*`,`%`],words:`足し算 引き算 掛け算 計算 余り 四則`,short:`数を計算する`,args:[[`+ - * /`,`足す・引く・掛ける・割る`],[`%`,`割った余り`]],examples:[{code:`SELECT 7 + 2 AS 和, 7 - 2 AS 差, 7 * 2 AS 積, 7 % 2 AS 余り`}],notes:[`どちらかが NULL なら結果も NULL。`,`日時の列どうしの引き算は日数にならない。DAYS_BETWEEN を使う。`],see:[`divide`,`round`,`days_between`]},{id:`divide`,group:`計算`,name:`/（割り算と整数）`,keys:[`/`],words:`割り算 0 になる 整数 切り捨て 割合 小数にならない`,short:`整数どうしの割り算は、小数点以下を切り捨てる`,body:["小数で求めるには、片方を小数にする。`* 1.0` か `* 100.0` を先に掛ける。"],examples:[{code:`SELECT 7 / 2 AS 整数どうし, 7 * 1.0 / 2 AS 小数,
       7 * 100.0 / 20 AS パーセント`}],notes:[`0 で割ると NULL になる（エラーにならない）。`],oracle:`整数どうしでも小数になる`,see:[`howto_rate`,`howto_share`,`round`,`nullif`]},{id:`concat_op`,group:`計算`,name:`||（文字の連結）`,keys:[`||`],words:`連結 文字をつなげる 結合`,short:`文字と文字を連結する`,form:`文字 || 文字`,examples:[{code:`SELECT KIND || '（' || ACTIVITY || '）' AS 見出し
FROM TBL_OBSERVATION
LIMIT 2`,part:`KIND || '（' || ACTIVITY || '）'`}],notes:[`1 つでも NULL があると、全体が NULL になる（Oracle は NULL を空として扱う）。CONCAT か COALESCE を使う。`],see:[`concat`,`coalesce`,`printf`]}],m=`FROM TBL_OBSERVATION`,h=[{id:`err_syntax`,group:`エラーメッセージ別`,name:`near "…": syntax error`,words:`構文エラー 書き方の間違い 文法`,short:`" " の中の語か、その直前の記述の誤り`,body:[`表示された語そのものより、**1 つ前**を先に確認する。多いのは次の 5 つ。`],args:[[`余分な「,」`,`SELECT の最後の列の後に「,」が残っている`],[`足りない「,」`,`列と列の間、関数の値の間`],[`句の順`,`WHERE → GROUP BY → HAVING → ORDER BY → LIMIT`],[`予約語の列名`,`ORDER・GROUP などを列の名前に使うときは " で囲む`],[`他の製品の書き方`,`DATE '2026-12-26'・FETCH FIRST・TOP・(+)`]],see:[`first`,`values_text`,`ora_date`,`ora_rownum`]},{id:`err_incomplete`,group:`エラーメッセージ別`,name:`incomplete input`,words:`途中で終わる 括弧 閉じていない`,short:`文が途中で終わっている。多くは「)」の閉じ忘れ`,body:[`「(」と「)」の数、CASE に対する END があるかを確認する。`],see:[`case`,`err_syntax`]},{id:`err_token`,group:`エラーメッセージ別`,name:`unrecognized token`,words:`全角 引用符 閉じ忘れ 記号`,short:`全角の空白・記号か、' の閉じ忘れ`,body:[`全角の空白、全角の引用符（’ ”）、全角の「，」「（」は使用不可。半角に修正する。`,`文字の中に ' を含めるときは '' と 2 つ書く。`],see:[`values_text`]},{id:`err_table`,group:`エラーメッセージ別`,name:`該当する表なし`,words:`no such table 表がない 名前`,short:`表の名前の間違いか、読み込んでいない表`,body:[`左の表の一覧から名前を押して入力すると確実。`,`ダッシュボードのデータの名前は、そのダッシュボードのパネルの中でのみ使用可能。「SQL・地図」の画面では使用不可。`,`DUAL は不要。連番を作成する GENERATE_SERIES はないため、WITH RECURSIVE で作成する。`],see:[`tables`,`board_data`,`ora_dual`,`recursive`]},{id:`err_column`,group:`エラーメッセージ別`,name:`該当する列なし`,words:`no such column 列がない 名前`,short:`列の名前の間違いか、文字を ' で囲んでいない`,body:['文字は \' で囲む。`WHERE ACTIVITY = 停泊` や `= "停泊"` と書くと、停泊という列として扱われる。',`WITH や FROM の括弧の中で指定していない列は、外側では使用不可。内側の SELECT に追加する。`,`SYSDATE・ROWNUM は Oracle の書き方。NOW()・LIMIT に読み替える。`],examples:[{title:`正しい書き方`,code:`SELECT COUNT(*) AS 件数\n${m}\nWHERE ACTIVITY = '停泊'`,part:`ACTIVITY = '停泊'`}],see:[`values_text`,`tables`,`ora_sysdate`]},{id:`err_function`,group:`エラーメッセージ別`,name:`no such function`,words:`関数がない 使えない関数`,short:`このページにない関数。多くは Oracle の関数`,body:[`名前の誤りがなければ、「Oracle からの読み替え」で代わりの書き方を確認する。`],see:[`ora_nvl`,`ora_to_char_date`,`ora_regexp`,`ora_sde`]},{id:`err_args`,group:`エラーメッセージ別`,name:`wrong number of arguments to function`,words:`引数の数 値の数`,short:`関数に渡す値の数が合わない`,body:[`関数の項目の「書き方」と照合する。Oracle とは異なり、3 つ目・4 つ目の値が指定不可の関数もある（INSTR など）。`,"`COUNT(DISTINCT 列, 列)` は使用不可。`COUNT(DISTINCT 列 || '/' || 列)` と連結する。"],see:[`instr`,`count`]},{id:`err_ambiguous`,group:`エラーメッセージ別`,name:`ambiguous column name`,words:`あいまい 同じ列名 どちらの表`,short:`同じ名前の列が 2 つの表にある`,body:["結合したときは、`o.IMAGE_ID` のように表の別名を付けて書く。"],examples:[{code:`SELECT o.IMAGE_ID, r.RATING
FROM TBL_OBSERVATION AS o
JOIN TBL_IMAGE_REVIEW AS r ON r.IMAGE_ID = o.IMAGE_ID
LIMIT 2`}],see:[`join`,`as`]},{id:`err_aggregate`,group:`エラーメッセージ別`,name:`misuse of aggregate・misuse of window function`,words:`集計 WHERE の中 COUNT`,short:`WHERE の中に集計や窓関数を書いている`,body:[`集計した値で絞り込むときは HAVING を使う。窓関数の値で絞り込むときは、WITH で一度まとめてから外側の WHERE で絞り込む。`,"集計の中に集計は記述不可（`SUM(COUNT(*))`）。WITH で段階に分ける。"],examples:[{code:`SELECT KIND, COUNT(*) AS 件数\n${m}\nGROUP BY KIND\nHAVING COUNT(*) >= 2`}],see:[`having`,`with`,`howto_latest`]},{id:`err_having`,group:`エラーメッセージ別`,name:`HAVING clause on a non-aggregate query`,words:`GROUP BY がない`,short:`GROUP BY なしで HAVING を使っている`,body:[`まとめる前の行を絞り込むなら WHERE を使い、まとめた後を絞り込むなら GROUP BY を追加する。`],see:[`having`,`where`,`group_by`]},{id:`err_union`,group:`エラーメッセージ別`,name:`UNION の列の数が合わない`,words:`do not have the same number of result columns`,short:`上と下の SELECT の列の数をそろえる`,body:["不足する列は NULL か '' で補う。`SELECT KIND, NULL FROM …`"],see:[`union`]},{id:`err_order`,group:`エラーメッセージ別`,name:`ORDER BY term out of range`,words:`番号 列の数`,short:`ORDER BY・GROUP BY の番号が、SELECT の列の数を超えている`,see:[`order_by`,`group_by`]},{id:`err_subselect`,group:`エラーメッセージ別`,name:`row value misused・sub-select returns … columns`,words:`副問い合わせ 列の数`,short:`= や IN の中の SELECT に、列を 2 つ以上書いている`,body:[`内側の SELECT は 1 列にする。`],see:[`subquery`,`in`]},{id:`err_value`,group:`エラーメッセージ別`,name:`値が未入力: :名前`,words:`パラメーター バインド`,short:`:名前 の値の欄が空`,body:["入力欄の下の欄に値を入力する。空のときに「すべて」にするなら、ダッシュボードでの書き方 `(:名前 = '' OR 列 = :名前)` を使う。"],see:[`parameter`,`board_parameter`]},{id:`err_one`,group:`エラーメッセージ別`,name:`一度に実行可能な文は 1 つ`,words:`セミコロン 複数の文 ;`,short:`「;」の後に次の文がある`,body:[`使わない文を -- で無効にするか削除する。段階に分けるだけなら WITH にまとめる。`],see:[`with`,`comment`]},{id:`err_readonly`,group:`エラーメッセージ別`,name:`読み取り（SELECT）以外の文は実行不可`,words:`UPDATE INSERT 書き込み`,short:`このページは読み取り専用`,see:[`ora_write`]},{id:`err_limit`,group:`エラーメッセージ別`,name:`件数が上限を超えたため取得を中止`,words:`100,000 行 多すぎる 重い 遅い`,short:`1 つの表から読み込む行数が過多。WHERE で絞り込む`,body:["期間の絞り込みが最も効果的。列をそのまま比較する条件（`IMAGE_TIME >= '2026-12-01'`）はサーバーへ送られ、読み込む行数が減る。","`YEAR(IMAGE_TIME) = 2026` のように列に関数を使った条件は、サーバーへ送信不可の場合がある。「読み込み計画」で、すべての行を読み込む表とその理由を確認する。",`それ以上の行数が必要なときは、画面の右上の「表ごとの上限」を引き上げる。`],see:[`where`,`howto_30days`,`board_period`,`read_condition`]},{id:`err_json`,group:`エラーメッセージ別`,name:`malformed JSON`,words:`JSON の形`,short:`JSON でない文字を JSON の関数に渡している`,see:[`json_extract`,`howto_split`]},{id:`err_minus`,group:`結果が想定と異なる`,name:`日時の差が 0 になる`,words:`引き算 日数 年の差`,short:`日時は文字のため、引き算は年どうしの差になる`,body:[`DAYS_BETWEEN・HOURS_BETWEEN を使う。引き算があると、結果の上に「日数の差に変換して実行」が表示される。`],examples:[{code:`SELECT '2026-12-26' - '2026-12-01' AS 引き算,
       DAYS_BETWEEN('2026-12-01', '2026-12-26') AS 日数`,part:`DAYS_BETWEEN(IMAGE_TIME, CREATED_AT)`}],see:[`days_between`,`date_text`]},{id:`err_zero_rate`,group:`結果が想定と異なる`,name:`割合が 0 や 100 になる`,words:`割り算 整数 小数が出ない`,short:`整数どうしの割り算で、小数点以下が切り捨てられている`,body:["先に `100.0` を掛ける。"],examples:[{code:`SELECT 3 / 10 * 100 AS 間違い, 3 * 100.0 / 10 AS 正しい`}],see:[`divide`,`howto_rate`]},{id:`err_double`,group:`結果が想定と異なる`,name:`結合で件数・合計が増える`,words:`倍になる 重複 JOIN 多い`,short:`相手の表に、同じ値の行が 2 つ以上ある`,body:["数えるなら `COUNT(DISTINCT o.OBS_ID)`。合計するなら、相手を先に GROUP BY で 1 行にまとめてから結合する。有無のみを調べるなら EXISTS を使う。"],see:[`join`,`exists`,`with`]},{id:`err_empty`,group:`結果が想定と異なる`,name:`0 件になる`,words:`出てこない 何も出ない 空 該当なし`,short:`条件が厳しいか、値の書き方に誤りがある`,args:[[`= NULL`,`常に一致しない。IS NULL と書く`],[`NOT IN (SELECT …)`,`中に NULL があると 0 件。NOT EXISTS に変更する`],[`値の違い`,`SELECT DISTINCT 列 で、実際に入っている値を確認する。前後の空白・全角にも注意`],[`日付`,`'2026/12/26' や '2026-1-5' では比較不可。'2026-01-05' と書く`],[`読み込み条件`,`左の表の一覧に「条件」の印があれば、先に絞り込まれている`]],see:[`is_null`,`howto_missing`,`distinct`,`date_text`]},{id:`err_sort`,group:`結果が想定と異なる`,name:`10 が 9 より前に並ぶ`,words:`並び順 文字の順 数の順`,short:`数が文字として保存されている。CAST で数に変換して並べる`,examples:[{code:`WITH 表(値) AS (VALUES ('9'), ('10'), ('100'))
SELECT 値
FROM 表
ORDER BY CAST(値 AS REAL)`,part:`ORDER BY CAST(値 AS REAL)`}],see:[`cast`,`typeof`,`order_by`]}],g=`FROM TBL_OBSERVATION`,_=[{id:`count`,group:`集計`,name:`COUNT`,keys:[`COUNT`],words:`件数 数える 行数 個数 種類の数`,short:`行の数を数える`,form:`COUNT(*)
COUNT(列)
COUNT(DISTINCT 列)`,args:[[`COUNT(*)`,`すべての行`],[`COUNT(列)`,`列が空（NULL）でない行`],[`COUNT(DISTINCT 列)`,`値の種類の数`]],examples:[{code:`SELECT COUNT(*) AS 件数,\n       COUNT(LENGTH_M) AS 長さあり,\n       COUNT(DISTINCT IMAGE_ID) AS 画像の数\n${g}`,part:`COUNT(*)`}],see:[`group_by`,`filter`,`sum`,`howto_count`]},{id:`sum`,group:`集計`,name:`SUM・TOTAL`,keys:[`SUM`,`TOTAL`],words:`合計 総数 足し合わせる 累計`,short:`合計を求める`,form:`SUM(列)
TOTAL(列)`,args:[[`SUM`,`合計。行がなければ NULL`],[`TOTAL`,`合計（小数）。行がなければ 0`]],examples:[{code:`SELECT KIND, SUM(QUANTITY) AS 数量\n${g}\nGROUP BY KIND\nORDER BY 数量 DESC`,part:`SUM(QUANTITY)`}],see:[`count`,`avg`,`howto_running`,`howto_rate`]},{id:`avg`,group:`集計`,name:`AVG`,keys:[`AVG`],words:`平均`,short:`平均を求める（空の値は数えない）`,form:`AVG(列)`,examples:[{code:`SELECT ROUND(AVG(LENGTH_M), 1) AS 平均の長さ\n${g}\nWHERE KIND LIKE '船舶%'`,part:`ROUND(AVG(LENGTH_M), 1)`}],see:[`median`,`round`,`stddev`,`howto_moving`]},{id:`min_max`,group:`集計`,name:`MIN・MAX`,keys:[`MIN`,`MAX`],words:`最小 最大 最新 最古 大きいほう 小さいほう`,short:`最小・最大を求める。日時なら最も古い・新しいもの`,form:`MAX(列)
MAX(値, 値, …)`,args:[[`MAX(列)`,`集計。まとまりの中の最大`],[`MAX(値, 値, …)`,`1 行の中で最も大きい値（Oracle の GREATEST）。1 つでも NULL なら NULL`]],examples:[{code:`SELECT KIND, MIN(IMAGE_TIME) AS 最初, MAX(IMAGE_TIME) AS 最新\n${g}\nGROUP BY KIND`,part:`MAX(IMAGE_TIME)`},{title:`1 行の中で比べる`,code:`SELECT MAX(3, 8, 5) AS 大きいほう, MIN(3, 8, 5) AS 小さいほう`}],notes:[`MAX と併せて書いた他の列は、最大の行の値になる（SQLite のみの動作）。`],see:[`howto_latest`,`row_number`]},{id:`percentile`,group:`集計`,name:`PERCENTILE`,keys:[`PERCENTILE`,`PERCENTILE_CONT`,`PERCENTILE_DISC`],words:`パーセンタイル 分位 四分位 上位 90%`,short:`小さい順に数えて、指定した % の位置にある値`,form:`PERCENTILE(列, 0〜100)
PERCENTILE_CONT(列, 0〜1)
PERCENTILE_DISC(列, 0〜1)`,args:[[`CONT`,`間の値を補間して求める`],[`DISC`,`実際にある値から選択する`]],examples:[{code:`SELECT PERCENTILE(LENGTH_M, 50) AS 中央,\n       PERCENTILE(LENGTH_M, 90) AS 上から1割\n${g}`,part:`PERCENTILE(LENGTH_M, 90)`}],oracle:`PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY 列)。WITHIN GROUP の書き方は使用不可`,see:[`median`,`ntile`]},{id:`group_concat`,group:`集計`,name:`GROUP_CONCAT・STRING_AGG`,keys:[`GROUP_CONCAT`,`STRING_AGG`],words:`並べる つなげる 1 行にまとめる カンマ区切り 一覧`,short:`まとまりの中の値を、1 つの文字列に連結する`,form:`GROUP_CONCAT(列, '区切り' ORDER BY 列)
GROUP_CONCAT(DISTINCT 列)`,examples:[{code:`SELECT IMAGE_ID,\n       GROUP_CONCAT(KIND, '、' ORDER BY KIND) AS 写っていたもの\n${g}\nGROUP BY IMAGE_ID`,part:`GROUP_CONCAT(KIND, '、' ORDER BY KIND)`}],notes:[`DISTINCT を付けると区切りは「,」に固定される。別の区切りにするときは、先に SELECT DISTINCT でまとめる。`],oracle:`LISTAGG(列, '、') WITHIN GROUP (ORDER BY 列)`,see:[`group_by`,`json_group_array`,`concat`]},{id:`filter`,group:`集計`,name:`FILTER（条件付きの集計）`,keys:[`FILTER`],words:`条件付き 件数 条件に合うものだけ COUNTIF SUMIF`,short:`条件に合う行だけを集計する`,form:`集計(列) FILTER (WHERE 条件)`,examples:[{code:`SELECT KIND, COUNT(*) AS 全体,\n       COUNT(*) FILTER (WHERE ACTIVITY = '停泊') AS 停泊\n${g}\nWHERE KIND LIKE '船舶%'\nGROUP BY KIND`,part:`COUNT(*) FILTER (WHERE ACTIVITY = '停泊')`}],oracle:`SUM(CASE WHEN 条件 THEN 1 ELSE 0 END)。この書き方も使用可能`,see:[`howto_pivot`,`howto_rate`,`case`]},{id:`substr`,group:`文字`,name:`SUBSTR`,keys:[`SUBSTR`,`SUBSTRING`],words:`一部を取り出す 切り出し 先頭 末尾 左から 右から LEFT RIGHT`,short:`文字の一部を取り出す`,form:`SUBSTR(文字, 開始位置, 文字数)`,args:[[`開始位置`,`1 から数える。負の数は末尾から数える`],[`文字数`,`省略すると末尾まで`]],examples:[{code:`SELECT SUBSTR('IMG-20261226', 1, 3) AS 先頭,
       SUBSTR('IMG-20261226', 5) AS 途中から,
       SUBSTR('IMG-20261226', -4) AS 後ろの4文字`,part:`SUBSTR(IMAGE_ID, 1, 3)`}],see:[`instr`,`replace`,`path_head`]},{id:`instr`,group:`文字`,name:`INSTR`,keys:[`INSTR`],words:`位置 何文字目 含む 検索`,short:`文字が現れる位置（何文字目か。なければ 0）`,form:`INSTR(文字, 探す文字)`,examples:[{code:`SELECT INSTR('船舶 > 貨物船', ' > ') AS 位置,
       SUBSTR('船舶 > 貨物船', INSTR('船舶 > 貨物船', ' > ') + 3) AS 後ろ`,part:`INSTR(KIND, ' > ')`}],notes:[`検索を開始する位置（Oracle の 3 つ目の値）は指定不可。`],see:[`substr`,`like`]},{id:`length`,group:`文字`,name:`LENGTH`,keys:[`LENGTH`],words:`文字数 長さ 桁数 LEN`,short:`文字の数`,form:`LENGTH(文字)`,examples:[{code:`SELECT LENGTH('貨物船') AS 文字数`,part:`LENGTH(NOTE)`}],see:[`substr`,`trim`]},{id:`replace`,group:`文字`,name:`REPLACE`,keys:[`REPLACE`],words:`置き換え 置換 文字を消す 取り除く`,short:`文字を他の文字に置き換える`,form:`REPLACE(文字, 探す文字, 置き換える文字)`,examples:[{code:`SELECT DISTINCT REPLACE(KIND, ' > ', '／') AS 種別\n${g}\nLIMIT 2`,part:`REPLACE(KIND, ' > ', '／')`}],see:[`substr`,`trim`,`howto_split`]},{id:`trim`,group:`文字`,name:`TRIM・LTRIM・RTRIM`,keys:[`TRIM`,`LTRIM`,`RTRIM`],words:`空白を除く 余分な空白 スペース`,short:`前後の空白（または指定した文字）を取り除く`,form:`TRIM(文字)
TRIM(文字, 取り除く文字の並び)`,args:[[`LTRIM`,`前のみ`],[`RTRIM`,`後ろのみ`]],examples:[{code:`SELECT TRIM('  OPT-X1 ') AS 空白を除く,
       LTRIM('00042', '0') AS 前の0を除く`,part:`TRIM(NOTE)`}],notes:["全角の空白は取り除かない。`TRIM(列, ' 　')` のように並べて書く。"],see:[`replace`,`length`]},{id:`upper_lower`,group:`文字`,name:`UPPER・LOWER`,keys:[`UPPER`,`LOWER`,`INITCAP`],words:`大文字 小文字 変換`,short:`半角の英字を大文字・小文字にする`,form:`UPPER(文字)
LOWER(文字)`,examples:[{code:`SELECT UPPER('opt-x1') AS 大文字, LOWER('SAR-Y1') AS 小文字`,part:`UPPER(SATELLITE)`}],notes:[`全角の英字は変わらない。衛星名の表記の違いをそろえるには NAME_KEY を使う。`],see:[`name_key`,`like`]},{id:`concat`,group:`文字`,name:`CONCAT・CONCAT_WS`,keys:[`CONCAT`,`CONCAT_WS`],words:`文字をつなぐ 連結 区切り`,short:`値を連結する。空の値（NULL）は無視する`,form:`CONCAT(値, 値, …)
CONCAT_WS('区切り', 値, 値, …)`,examples:[{code:`SELECT CONCAT(KIND, '：', NOTE) AS 見出し,\n       CONCAT_WS('・', SATELLITE, OBSERVER) AS 並び\n${g}\nLIMIT 2`,part:`CONCAT_WS('・', SATELLITE, OBSERVER)`}],see:[`concat_op`,`group_concat`]},{id:`printf`,group:`文字`,name:`PRINTF・FORMAT`,keys:[`PRINTF`,`FORMAT`],words:`書式 0 埋め ゼロ埋め 桁区切り カンマ 小数の桁 TO_CHAR 単位`,short:`数を指定した書式の文字にする（0 埋め・桁区切り・小数の桁）`,form:`PRINTF('書式', 値, …)`,args:[[`%d`,`整数`],[`%05d`,`5 桁に 0 で埋める`],[`%,d`,`3 桁ごとに「,」`],[`%.1f`,`小数第 1 位まで`],[`%s`,`文字`],[`%%`,`% そのもの`]],examples:[{code:`SELECT PRINTF('%05d', 42) AS 埋める,
       PRINTF('%,d', 1234567) AS 区切る,
       PRINTF('%.1f%%', 12.34) AS 割合`,part:`PRINTF('%.1f%%', )`}],notes:[`結果は文字になる。グラフの値や並べ替えには元の数を使う。`],oracle:`TO_CHAR(数, 'FM999,990.0')`,see:[`round`,`strftime`,`ora_to_char_number`]},{id:`char`,group:`文字`,name:`CHAR・UNICODE・HEX`,keys:[`CHAR`,`UNICODE`,`HEX`,`CHR`],words:`文字コード 改行 タブ 制御文字`,short:`文字コードから文字を作成する、文字コードを調べる`,form:`CHAR(番号)
UNICODE(文字)
HEX(値)`,examples:[{title:`改行を「／」に置き換える`,code:`SELECT REPLACE('1 行目' || CHAR(10) || '2 行目', CHAR(10), '／') AS 文,
       UNICODE('A') AS 番号`,part:`REPLACE(NOTE, CHAR(10), ' ')`}],oracle:`CHR(番号)`,see:[`replace`]},{id:`round`,group:`数`,name:`ROUND`,keys:[`ROUND`],words:`四捨五入 丸める 小数の桁`,short:`四捨五入する`,form:`ROUND(数)
ROUND(数, 小数の桁)`,examples:[{code:`SELECT ROUND(12.345, 1) AS 小数1桁, ROUND(12.5) AS 整数,
       ROUND(1234 / 100.0) * 100 AS 百の位`,part:`ROUND(LENGTH_M, 1)`}],notes:[`負の桁（十の位・百の位）は使用不可。割ってから四捨五入し、掛け直す。`],see:[`floor`,`printf`,`divide`]},{id:`floor`,group:`数`,name:`FLOOR・CEIL・TRUNC`,keys:[`FLOOR`,`CEIL`,`CEILING`,`TRUNC`],words:`切り捨て 切り上げ 整数にする`,short:`切り捨て・切り上げ`,form:`FLOOR(数)
CEIL(数)
TRUNC(数)`,args:[[`FLOOR`,`その数を超えない最大の整数`],[`CEIL`,`その数を下回らない最小の整数`],[`TRUNC`,`小数点以下を切り捨てる`]],examples:[{code:`SELECT FLOOR(12.7) AS 切り捨て, CEIL(12.1) AS 切り上げ,
       TRUNC(-12.7) AS 小数を捨てる`,part:`FLOOR(LENGTH_M / 50) * 50`}],notes:[`日時の TRUNC（Oracle）は DATE か STRFTIME に読み替える。`],see:[`round`,`howto_bins`,`ora_trunc`]},{id:`abs`,group:`数`,name:`ABS・SIGN`,keys:[`ABS`,`SIGN`],words:`絶対値 符号 プラス マイナス`,short:`絶対値、正負（1・0・-1）`,form:`ABS(数)
SIGN(数)`,examples:[{code:`SELECT ABS(-12.5) AS 絶対値, SIGN(-12.5) AS 符号`,part:`ABS()`}],see:[`round`]},{id:`power`,group:`数`,name:`SQRT・POWER・EXP・LN・LOG`,keys:[`SQRT`,`POWER`,`POW`,`EXP`,`LN`,`LOG`,`LOG10`,`LOG2`,`MOD`],words:`平方根 べき乗 対数 指数 二乗 余り`,short:`平方根・べき乗・対数・余り`,form:`SQRT(数)
POWER(数, 指数)
LN(数)
LOG(数)
MOD(数, 割る数)`,args:[[`LN`,`自然対数`],[`LOG・LOG10`,`10 を底とする対数`],[`LOG(底, 数)`,`底を指定した対数`],[`MOD`,`割った余り`]],examples:[{code:`SELECT SQRT(16) AS 平方根, POWER(2, 10) AS べき乗,
       LOG(1000) AS 対数, MOD(17, 5) AS 余り`}],see:[`trig`,`plus`]},{id:`trig`,group:`数`,name:`SIN・COS・TAN・RADIANS`,keys:[`SIN`,`COS`,`TAN`,`ASIN`,`ACOS`,`ATAN`,`ATAN2`,`RADIANS`,`DEGREES`,`PI`],words:`三角関数 角度 ラジアン 度 円周率 方位`,short:`三角関数。角度は RADIANS で度から変換して渡す`,form:`SIN(RADIANS(度))
DEGREES(ATAN2(縦, 横))
PI()`,examples:[{code:`SELECT ROUND(SIN(RADIANS(30)), 3) AS 正弦,
       ROUND(DEGREES(ATAN2(1, 1)), 1) AS 角度`}],see:[`power`,`st_distance_km`]},{id:`random`,group:`数`,name:`RANDOM`,keys:[`RANDOM`],words:`乱数 無作為 ランダム 抽出 サンプリング`,short:`乱数。無作為に抽出するときに使う`,form:`ORDER BY RANDOM() LIMIT 件数`,examples:[{title:`無作為に 3 件`,code:`SELECT OBS_ID, KIND\n${g}\nORDER BY RANDOM()\nLIMIT 3`,part:`ORDER BY RANDOM()`,varies:`実行のたびに変わる`}],see:[`limit`,`order_by`]},{id:`date`,group:`日付と時刻`,name:`DATE・TIME・DATETIME`,keys:[`DATE`,`TIME`,`DATETIME`],words:`日付だけ 時刻だけ 足す 引く 何日後 何日前 月初 月末 先月 ADD_MONTHS LAST_DAY`,short:`日付・時刻だけを取り出す、日時を足し引きする`,form:`DATE(日時)
DATE(日時, '修飾子', …)`,args:[[`DATE`,`2026-12-26 の形`],[`TIME`,`09:30:00 の形`],[`DATETIME`,`2026-12-26 09:30:00 の形`],[`'+7 days'`,`日数を加算する（'-7 days' は減算）。hours・minutes・months・years も使用可能`],[`'start of month'`,`月の初日（start of year・start of day も使用可能）`],[`'weekday 1'`,`次の月曜（0 は日曜。その日が月曜ならその日）`]],examples:[{code:`SELECT DATE('2026-12-26 09:30:00') AS 日付,
       DATE('2026-12-26', '-30 days') AS 三十日前,
       DATETIME('2026-12-26 09:30:00', '+90 minutes') AS 九十分後`,part:`DATE(IMAGE_TIME)`},{title:`月初と月末`,code:`SELECT DATE('2026-12-26', 'start of month') AS 月初,
       DATE('2026-12-26', 'start of month', '+1 month', '-1 day') AS 月末`,part:`DATE(IMAGE_TIME, 'start of month')`}],notes:["`DATE('now')` は世界時（UTC）の日付のため、日本時間の 9 時より前は前日になる。今日の日付を求めるには `DATE(NOW())` と書く。",`1/31 に '+1 month' を加算すると 3/3 になる。月末にそろえるには、最後に 'floor' を追加する。`],see:[`now`,`strftime`,`days_between`,`howto_30days`,`howto_this_month`]},{id:`strftime`,group:`日付と時刻`,name:`STRFTIME`,keys:[`STRFTIME`],words:`書式 日付の形 月ごと 年月 週番号 四半期 TO_CHAR フォーマット`,short:`日時を指定した書式の文字にする（'%Y-%m' は 2026-12）`,form:`STRFTIME('書式', 日時, '修飾子', …)`,args:[[`%Y %m %d`,`年・月・日（2 桁）`],[`%H %M %S`,`時・分・秒`],[`%j`,`年初からの日数`],[`%u`,`曜日（月曜 1〜日曜 7）`],[`%w`,`曜日（日曜 0〜土曜 6）`],[`%G-W%V`,`週の番号（月曜始まり）`]],examples:[{code:`SELECT STRFTIME('%Y-%m', '2026-12-26 09:30:00') AS 年月,
       STRFTIME('%Y年%m月%d日', '2026-12-26') AS 和文,
       STRFTIME('%G-W%V', '2026-12-26') AS 週`,part:`STRFTIME('%Y-%m', IMAGE_TIME)`}],notes:[`書式が先、日時が後（Oracle の TO_CHAR と逆）。`,`結果は文字になる。数として使うなら YEAR・MONTH・DAY・HOUR。`],oracle:`TO_CHAR(日時, 'YYYY-MM')`,see:[`howto_month`,`date`,`year_month`,`ora_to_char_date`]},{id:`julianday`,group:`日付と時刻`,name:`JULIANDAY・UNIXEPOCH・TIMEDIFF`,keys:[`JULIANDAY`,`UNIXEPOCH`,`TIMEDIFF`],words:`通し日数 秒 エポック 経過 差`,short:`日時を通し番号（日・秒）にする、差を文字で求める`,form:`JULIANDAY(日時)
UNIXEPOCH(日時)
TIMEDIFF(終了, 開始)`,examples:[{code:`SELECT UNIXEPOCH('2026-12-26 09:30:00') - UNIXEPOCH('2026-12-26 09:00:00') AS 秒,
       TIMEDIFF('2026-12-26 09:30:00', '2026-12-25 08:00:00') AS 差`}],notes:[`差を数で求めるなら、DAYS_BETWEEN・HOURS_BETWEEN・MINUTES_BETWEEN のほうが簡単。`],see:[`days_between`,`date`]},{id:`coalesce`,group:`空の値と型`,name:`COALESCE・IFNULL`,keys:[`COALESCE`,`IFNULL`],words:`空なら 代わりの値 NULL を 0 に 置き換え`,short:`空（NULL）なら代わりの値にする`,form:`COALESCE(値, 代わりの値, …)
IFNULL(値, 代わりの値)`,body:[`左から順に調べ、最初の空でない値を返す。IFNULL は値が 2 つのみの簡略形。`],examples:[{code:`SELECT OBS_ID, COALESCE(NOTE, '（備考なし）') AS 備考\n${g}\nLIMIT 3`,part:`COALESCE(NOTE, '')`}],oracle:`NVL(値, 代わりの値)`,see:[`nullif`,`is_null`,`ora_nvl`]},{id:`nullif`,group:`空の値と型`,name:`NULLIF`,keys:[`NULLIF`],words:`0 で割る 空にする ゼロ除算`,short:`2 つの値が同じなら NULL にする`,form:`NULLIF(値, 値)`,examples:[{title:`空の文字を NULL にそろえてから代わりの値に置き換える`,code:`SELECT COALESCE(NULLIF('', ''), '（なし）') AS 備考`,part:`NULLIF(NOTE, '')`}],see:[`coalesce`,`divide`]},{id:`iif`,group:`空の値と型`,name:`IIF・IF`,keys:[`IIF`,`IF`],words:`もし 条件分岐 場合分け`,short:`条件に合えば 1 つ目、合わなければ 2 つ目の値`,form:`IIF(条件, 合うとき, 合わないとき)`,examples:[{code:`SELECT OBS_ID, IIF(LENGTH_M >= 200, '大型', 'それ以外') AS 大きさ\n${g}\nLIMIT 3`,part:`IIF(LENGTH_M >= 200, '大型', 'それ以外')`}],see:[`case`,`filter`]},{id:`typeof`,group:`空の値と型`,name:`TYPEOF`,keys:[`TYPEOF`],words:`型を調べる 文字か数か`,short:`値の型を調べる（integer・real・text・null）`,form:`TYPEOF(値)`,examples:[{code:`SELECT TYPEOF(180) AS 整数, TYPEOF(1.5) AS 小数,
       TYPEOF('180') AS 文字, TYPEOF(NULL) AS 空`,part:`TYPEOF(QUANTITY)`}],notes:[`並べ替えが「10, 100, 9」のようになるときは、数が文字として保存されている。CAST で数に変換する。`],see:[`cast`]},{id:`over`,group:`行を残したまま集計（窓関数）`,name:`OVER・PARTITION BY`,keys:[`OVER`,`PARTITION BY`,`PARTITION`,`WINDOW`],words:`ウィンドウ関数 分析関数 グループごと 行を減らさない`,short:`行をまとめずに、行ごとに集計の値を付ける`,form:`集計(列) OVER (PARTITION BY 分ける列 ORDER BY 並べる列)`,args:[[`PARTITION BY`,`この列の値ごとに分けて計算（省略すると全体）`],[`ORDER BY`,`指定すると、先頭からその行までの集計（累計）になる`]],body:[`GROUP BY は行をまとめて減らすが、OVER は元の行を残したまま隣に値を付ける。`],examples:[{title:`種別ごとの平均との差`,code:`SELECT OBS_ID, KIND, LENGTH_M,\n       ROUND(LENGTH_M - AVG(LENGTH_M) OVER (PARTITION BY KIND), 1) AS 平均との差\n${g}\nWHERE KIND LIKE '船舶%'\nLIMIT 4`,part:`AVG(LENGTH_M) OVER (PARTITION BY KIND)`}],notes:[`WHERE の中には記述不可。WITH で一度まとめてから絞り込む。`],see:[`row_number`,`lag`,`frame`,`howto_running`,`howto_share`]},{id:`row_number`,group:`行を残したまま集計（窓関数）`,name:`ROW_NUMBER・RANK・DENSE_RANK`,keys:[`ROW_NUMBER`,`RANK`,`DENSE_RANK`],words:`順位 番号を付ける ランキング 連番 最新の 1 件`,short:`並びの順に番号・順位を付ける`,form:`ROW_NUMBER() OVER (PARTITION BY 分ける列 ORDER BY 並べる列)`,args:[[`ROW_NUMBER`,`1, 2, 3, 4（同じ値でも続き番号）`],[`RANK`,`1, 2, 2, 4（同じ値は同じ順位、次の順位は欠番）`],[`DENSE_RANK`,`1, 2, 2, 3（同じ値は同じ順位、次の順位は連続）`]],examples:[{code:`SELECT KIND, QUANTITY,\n       ROW_NUMBER() OVER (ORDER BY QUANTITY DESC, OBS_ID) AS 番号,\n       RANK() OVER (ORDER BY QUANTITY DESC) AS 順位,\n       DENSE_RANK() OVER (ORDER BY QUANTITY DESC) AS 詰めた順位\n${g}\nORDER BY 番号\nLIMIT 5`,part:`ROW_NUMBER() OVER (PARTITION BY KIND ORDER BY IMAGE_TIME DESC)`}],see:[`howto_latest`,`over`,`ntile`]},{id:`lag`,group:`行を残したまま集計（窓関数）`,name:`LAG・LEAD`,keys:[`LAG`,`LEAD`],words:`前の行 次の行 前回 前月 差 増減 間隔`,short:`前の行（LAG）・次の行（LEAD）の値`,form:`LAG(列, 何行前, 行がないときの値) OVER (ORDER BY 並べる列)`,args:[[`何行前`,`省略すると 1`],[`行がないときの値`,`省略すると NULL`]],examples:[{code:`SELECT IMAGE_TIME, LENGTH_M,\n       LAG(LENGTH_M) OVER (ORDER BY IMAGE_TIME) AS 前の長さ\n${g}\nWHERE KIND = '船舶 > タンカー'`,part:`LAG(IMAGE_TIME) OVER (PARTITION BY KIND ORDER BY IMAGE_TIME)`}],see:[`howto_previous`,`howto_interval`,`over`]},{id:`first_value`,group:`行を残したまま集計（窓関数）`,name:`FIRST_VALUE・LAST_VALUE・NTH_VALUE`,keys:[`FIRST_VALUE`,`LAST_VALUE`,`NTH_VALUE`],words:`最初の値 最後の値 初回`,short:`まとまりの中の最初・最後・n 番目の値`,form:`FIRST_VALUE(列) OVER (PARTITION BY 分ける列 ORDER BY 並べる列)`,examples:[{code:`SELECT OBS_ID, KIND,\n       FIRST_VALUE(IMAGE_TIME) OVER (PARTITION BY KIND ORDER BY IMAGE_TIME) AS 初めて見た日時\n${g}\nWHERE KIND LIKE '船舶%'\nORDER BY OBS_ID\nLIMIT 4`,part:`FIRST_VALUE(IMAGE_TIME) OVER (PARTITION BY KIND ORDER BY IMAGE_TIME)`}],notes:[`LAST_VALUE は、ORDER BY のみの場合、その行までの最後（その行自身）になる。並び順を逆にして FIRST_VALUE を使うほうが確実。`],see:[`frame`,`min_max`,`over`]},{id:`ntile`,group:`行を残したまま集計（窓関数）`,name:`NTILE・PERCENT_RANK・CUME_DIST`,keys:[`NTILE`,`PERCENT_RANK`,`CUME_DIST`],words:`等分 分位 上位何パーセント 四分位`,short:`並びを n 組に等分する、並びの中の位置を 0〜1 で求める`,form:`NTILE(組の数) OVER (ORDER BY 列)
PERCENT_RANK() OVER (ORDER BY 列)`,examples:[{code:`SELECT KIND, LENGTH_M,\n       NTILE(3) OVER (ORDER BY LENGTH_M) AS 組\n${g}\nWHERE LENGTH_M IS NOT NULL\nORDER BY LENGTH_M`,part:`NTILE(4) OVER (ORDER BY LENGTH_M)`}],see:[`percentile`,`row_number`]},{id:`frame`,group:`行を残したまま集計（窓関数）`,name:`ROWS BETWEEN（集計する行の範囲）`,keys:[`ROWS`,`RANGE`,`PRECEDING`,`FOLLOWING`,`CURRENT`,`CURRENT ROW`,`UNBOUNDED`],words:`移動平均 直近 n 行 範囲 累計`,short:`その行の前後何行を集計するかを指定する`,form:`OVER (ORDER BY 列 ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)`,args:[[`n PRECEDING`,`n 行前`],[`n FOLLOWING`,`n 行後`],[`CURRENT ROW`,`その行`],[`UNBOUNDED PRECEDING`,`先頭から`]],examples:[{title:`前後 1 行ずつの平均`,code:`SELECT OBS_ID, LENGTH_M,\n       ROUND(AVG(LENGTH_M) OVER (ORDER BY OBS_ID ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING), 1) AS 平均\n${g}\nLIMIT 4`,part:`ROWS BETWEEN 6 PRECEDING AND CURRENT ROW`}],see:[`howto_moving`,`howto_running`,`over`]},{id:`json_extract`,group:`JSON`,name:`JSON_EXTRACT・->>`,keys:[`JSON_EXTRACT`,`->`,`->>`],words:`JSON 取り出す 値 キー 属性`,short:`JSON の文字から値を取り出す`,form:`列 ->> '$.名前'
JSON_EXTRACT(列, '$.名前[0]')`,args:[[`$.名前`,`その名前の値`],[`$[0]`,`配列の 1 つ目（0 から数える）`]],examples:[{code:`SELECT '{"幅": 32, "塗装": ["赤", "白"]}' ->> '$.幅' AS 幅,
       JSON_EXTRACT('{"幅": 32, "塗装": ["赤", "白"]}', '$.塗装[1]') AS 二つ目`}],notes:["JSON でない文字を渡すと「malformed JSON」のエラー。`CASE WHEN JSON_VALID(列) THEN 列 ->> '$.名前' END` で回避する。"],see:[`json_each`,`json_group_array`]},{id:`json_each`,group:`JSON`,name:`JSON_EACH`,keys:[`JSON_EACH`,`JSON_TREE`,`JSON_ARRAY_LENGTH`,`JSON_VALID`],words:`並びを行に 展開 分割 縦にする`,short:`JSON の配列を 1 つずつ行にする`,form:`FROM 表, JSON_EACH(表.列) AS j`,args:[[`j.key`,`番号か名前`],[`j.value`,`値`]],examples:[{code:`SELECT j.key AS 番号, j.value AS 色
FROM JSON_EACH('["赤", "白", "灰"]') AS j`}],see:[`howto_split`,`json_extract`]},{id:`json_group_array`,group:`JSON`,name:`JSON_GROUP_ARRAY・JSON_OBJECT`,keys:[`JSON_GROUP_ARRAY`,`JSON_GROUP_OBJECT`,`JSON_OBJECT`,`JSON_ARRAY`],words:`JSON を作る 配列 まとめる`,short:`値から JSON を作成する`,form:`JSON_GROUP_ARRAY(列)
JSON_OBJECT('名前', 値, …)`,examples:[{code:`SELECT IMAGE_ID, JSON_GROUP_ARRAY(ACTIVITY) AS 活動\n${g}\nGROUP BY IMAGE_ID\nLIMIT 2`,part:`JSON_GROUP_ARRAY(ACTIVITY)`}],see:[`group_concat`,`json_each`]}],v=`FROM TBL_OBSERVATION`,y=[{id:`howto_count`,group:`数える`,name:`種別ごとの件数を数える`,words:`集計 グループ 多い順 内訳`,short:`GROUP BY でまとめて COUNT(*)`,examples:[{code:`SELECT KIND AS 種別, COUNT(*) AS 件数\n${v}\nGROUP BY KIND\nORDER BY 件数 DESC`}],see:[`group_by`,`count`,`path_head`]},{id:`howto_month`,group:`数える`,name:`月ごとの件数を数える`,words:`月別 毎月 推移 日ごと 週ごと 年ごと 時系列`,short:`STRFTIME('%Y-%m', 日時) でまとめる`,body:["日ごとは `DATE(IMAGE_TIME)`、週ごとは `STRFTIME('%G-W%V', IMAGE_TIME)`、年ごとは `YEAR(IMAGE_TIME)`。"],examples:[{code:`SELECT STRFTIME('%Y-%m', IMAGE_TIME) AS 月, COUNT(*) AS 件数\n${v}\nGROUP BY 1\nORDER BY 1`,part:`STRFTIME('%Y-%m', IMAGE_TIME)`}],see:[`strftime`,`howto_season`,`howto_zero_days`]},{id:`howto_season`,group:`数える`,name:`1〜12 月で比較する（年をまたいで合計）`,words:`季節 月別 毎年 同じ月`,short:`MONTH(日時) でまとめる`,examples:[{code:`SELECT MONTH(IMAGE_TIME) AS 月, COUNT(*) AS 件数\n${v}\nGROUP BY 1\nORDER BY 1`,part:`MONTH(IMAGE_TIME)`}],see:[`year_month`,`howto_month`]},{id:`howto_weekday`,group:`数える`,name:`曜日・時間帯で比較する`,words:`何曜日 平日 週末 何時`,short:`WEEKDAY(日時)・HOUR(日時) でまとめる`,examples:[{code:`SELECT WEEKDAY(IMAGE_TIME) AS 番号,\n       SUBSTR('月火水木金土日', WEEKDAY(IMAGE_TIME), 1) AS 曜日,\n       COUNT(*) AS 件数\n${v}\nGROUP BY 1, 2\nORDER BY 1`,part:`SUBSTR('月火水木金土日', WEEKDAY(IMAGE_TIME), 1)`}],see:[`year_month`]},{id:`howto_bins`,group:`数える`,name:`幅ごとに数える（分布）`,words:`ヒストグラム 度数分布 階級 50 m ごと 刻み`,short:`FLOOR(値 / 幅) * 幅 でまとめる`,examples:[{title:`長さを 50 m ごとに`,code:`SELECT FLOOR(LENGTH_M / 50) * 50 AS 以上, COUNT(*) AS 件数\n${v}\nWHERE LENGTH_M IS NOT NULL\nGROUP BY 1\nORDER BY 1`,part:`FLOOR(LENGTH_M / 50) * 50`}],see:[`floor`,`case`]},{id:`howto_pivot`,group:`数える`,name:`条件ごとの件数を横に並べる（クロス集計）`,words:`ピボット 縦横 行と列 PIVOT`,short:`COUNT(*) FILTER (WHERE …) を列の数だけ並べる`,examples:[{code:`SELECT KIND AS 種別,\n       COUNT(*) FILTER (WHERE ACTIVITY = '停泊') AS 停泊,\n       COUNT(*) FILTER (WHERE ACTIVITY = '航行') AS 航行\n${v}\nWHERE KIND LIKE '船舶%'\nGROUP BY KIND`}],notes:[`ダッシュボードでは、パネルの「クロス集計表」なら SQL を書かずに作成可能。`],see:[`filter`,`case`]},{id:`howto_zero_days`,group:`数える`,name:`記録のない日も 0 件として表示する`,words:`欠けた日 抜けた日 カレンダー 連続 日付を埋める`,short:`日付の一覧を作成し、LEFT JOIN で結合する`,examples:[{code:`WITH RECURSIVE 暦(日) AS (
  SELECT '2026-12-07'
  UNION ALL
  SELECT DATE(日, '+1 day') FROM 暦 WHERE 日 < '2026-12-10'
)
SELECT 暦.日, COUNT(o.OBS_ID) AS 件数
FROM 暦
LEFT JOIN TBL_OBSERVATION AS o ON DATE(o.IMAGE_TIME) = 暦.日
GROUP BY 暦.日
ORDER BY 暦.日`}],notes:[`COUNT(*) だと、記録のない日も 1 になる。相手の表の列を数える。`,`棒グラフと折れ線は、欠けた日・月を自動で補完する。グラフにするだけなら不要。`],see:[`recursive`,`left_join`,`howto_month`]},{id:`howto_share`,group:`割合と増減`,name:`全体に占める割合（構成比）を求める`,words:`比率 パーセント % 内訳 シェア`,short:`COUNT(*) * 100.0 / SUM(COUNT(*)) OVER ()`,examples:[{code:`SELECT KIND AS 種別, COUNT(*) AS 件数,\n       ROUND(COUNT(*) * 100.0 / SUM(COUNT(*)) OVER (), 1) AS 割合\n${v}\nGROUP BY KIND\nORDER BY 件数 DESC`,part:`ROUND(COUNT(*) * 100.0 / SUM(COUNT(*)) OVER (), 1)`}],see:[`divide`,`over`,`howto_rate`]},{id:`howto_rate`,group:`割合と増減`,name:`条件に合う割合（率）を求める`,words:`率 達成率 判読率 比率 パーセント`,short:`条件に合う件数 * 100.0 / 全体の件数`,examples:[{title:`停泊の割合`,code:`SELECT KIND,\n       ROUND(COUNT(*) FILTER (WHERE ACTIVITY = '停泊') * 100.0 / COUNT(*), 1) AS 停泊率\n${v}\nWHERE KIND LIKE '船舶%'\nGROUP BY KIND`,part:`ROUND(COUNT(*) FILTER (WHERE ACTIVITY = '停泊') * 100.0 / COUNT(*), 1)`}],notes:["`100.0` を `100` と書くと整数の割り算になり、小数点以下が切り捨てられる。"],see:[`divide`,`filter`,`board_metric`]},{id:`howto_previous`,group:`割合と増減`,name:`前の月との差を求める`,words:`前月比 前年比 増減 前回 変化 前日`,short:`月ごとに数えてから LAG で前の行を引く`,examples:[{code:`WITH 月別 AS (\n  SELECT STRFTIME('%Y-%m', IMAGE_TIME) AS 月, COUNT(*) AS 件数\n  ${v}\n  GROUP BY 1\n)\nSELECT 月, 件数, 件数 - LAG(件数) OVER (ORDER BY 月) AS 前月との差\nFROM 月別\nORDER BY 月`}],see:[`lag`,`with`,`howto_two_periods`]},{id:`howto_two_periods`,group:`割合と増減`,name:`2 つの期間を比較する`,words:`前期 今期 比較 期間比較 先月と今月`,short:`期間ごとの条件を付けた集計を並べる`,examples:[{code:`SELECT KIND,\n       COUNT(*) FILTER (WHERE IMAGE_TIME >= '2026-11-01' AND IMAGE_TIME < '2026-12-01') AS \"11 月\",\n       COUNT(*) FILTER (WHERE IMAGE_TIME >= '2026-12-01' AND IMAGE_TIME < '2027-01-01') AS \"12 月\"\n${v}\nGROUP BY KIND`}],see:[`filter`,`howto_previous`]},{id:`howto_running`,group:`割合と増減`,name:`累計を求める`,words:`積み上げ 合計 これまで 累積`,short:`SUM(…) OVER (ORDER BY 日時)`,examples:[{code:`WITH 月別 AS (\n  SELECT STRFTIME('%Y-%m', IMAGE_TIME) AS 月, COUNT(*) AS 件数\n  ${v}\n  GROUP BY 1\n)\nSELECT 月, 件数, SUM(件数) OVER (ORDER BY 月) AS 累計\nFROM 月別`,part:`SUM(件数) OVER (ORDER BY 月)`}],see:[`over`,`frame`]},{id:`howto_moving`,group:`割合と増減`,name:`移動平均を求める`,words:`ならす 平滑化 7 日平均 直近`,short:`AVG(…) OVER (ORDER BY 日 ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)`,examples:[{title:`3 行ずつの平均`,code:`WITH 日別 AS (\n  SELECT DATE(IMAGE_TIME) AS 日, SUM(QUANTITY) AS 数量\n  ${v}\n  GROUP BY 1\n)\nSELECT 日, 数量,\n       ROUND(AVG(数量) OVER (ORDER BY 日 ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 1) AS 移動平均\nFROM 日別`,part:`AVG(数量) OVER (ORDER BY 日 ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)`}],notes:[`行数で数えるため、欠けた日があると日数がずれる。先に日付の一覧で補完する。`],see:[`frame`,`howto_zero_days`]},{id:`howto_30days`,group:`期間で絞り込む`,name:`直近 30 日に絞り込む`,words:`最近 過去 1 週間 今日から 日前`,short:`日時 >= DATE(NOW(), '-30 days')`,examples:[{code:`SELECT OBS_ID, KIND, IMAGE_TIME\n${v}\nWHERE IMAGE_TIME >= DATE(NOW(), '-30 days')`,part:`IMAGE_TIME >= DATE(NOW(), '-30 days')`,varies:`実行した日時で変わる`}],notes:["`DAYS_BETWEEN(IMAGE_TIME, NOW()) <= 30` でも絞り込みは可能だが、サーバーへ送信不可のため全件を読み込み、遅くなる。列をそのまま比較する。"],see:[`now`,`date`,`howto_this_month`]},{id:`howto_this_month`,group:`期間で絞り込む`,name:`今月・先月・今年度に絞り込む`,words:`月初 年度 4 月始まり 当月`,short:`'start of month' で月の初日を求めて比較する`,examples:[{title:`今月`,code:`SELECT COUNT(*) AS 件数\n${v}\nWHERE IMAGE_TIME >= DATE(NOW(), 'start of month')`,part:`IMAGE_TIME >= DATE(NOW(), 'start of month')`,varies:`実行した日時で変わる`},{title:`先月`,code:`SELECT COUNT(*) AS 件数\n${v}\nWHERE IMAGE_TIME >= DATE(NOW(), 'start of month', '-1 month')\n  AND IMAGE_TIME < DATE(NOW(), 'start of month')`,part:`IMAGE_TIME >= DATE(NOW(), 'start of month', '-1 month') AND IMAGE_TIME < DATE(NOW(), 'start of month')`,varies:`実行した日時で変わる`},{title:`今年度（4 月から）`,code:`SELECT COUNT(*) AS 件数\n${v}\nWHERE IMAGE_TIME >= DATE(NOW(), '-3 months', 'start of year', '+3 months')`,part:`IMAGE_TIME >= DATE(NOW(), '-3 months', 'start of year', '+3 months')`,varies:`実行した日時で変わる`}],see:[`date`,`howto_30days`]},{id:`howto_between`,group:`期間で絞り込む`,name:`日付を指定して期間で絞り込む`,words:`いつからいつまで 開始日 終了日 範囲`,short:`日時 >= 開始日 AND 日時 < 終了日の翌日`,examples:[{title:`12/1 から 12/9 まで（9 日を含む）`,code:`SELECT OBS_ID, IMAGE_TIME\n${v}\nWHERE IMAGE_TIME >= '2026-12-01'\n  AND IMAGE_TIME < '2026-12-10'`,part:`IMAGE_TIME >= '2026-12-01' AND IMAGE_TIME < '2026-12-10'`}],notes:["`IMAGE_TIME <= '2026-12-09'` では、12/9 の 0 時より後の記録が含まれない。"],see:[`date_text`,`between`]},{id:`howto_delay`,group:`時間の差`,name:`所要時間の平均を求める`,words:`所要時間 遅れ リードタイム 撮像から登録まで 日数`,short:`AVG(HOURS_BETWEEN(開始, 終了))`,examples:[{title:`撮像から記録までの時間`,code:`SELECT SATELLITE, COUNT(*) AS 件数,\n       ROUND(AVG(HOURS_BETWEEN(IMAGE_TIME, CREATED_AT)), 1) AS 平均時間\n${v}\nGROUP BY SATELLITE`,part:`ROUND(AVG(HOURS_BETWEEN(IMAGE_TIME, CREATED_AT)), 1)`}],see:[`days_between`,`median`]},{id:`howto_interval`,group:`時間の差`,name:`前の記録からの間隔を求める`,words:`何日ぶり 空いた日数 頻度 再訪 周期`,short:`LAG で前の日時を取得し、DAYS_BETWEEN で差を求める`,examples:[{code:`SELECT KIND, IMAGE_TIME,\n       ROUND(DAYS_BETWEEN(LAG(IMAGE_TIME) OVER (PARTITION BY KIND ORDER BY IMAGE_TIME), IMAGE_TIME), 1) AS 間隔\n${v}\nWHERE KIND LIKE '車両%' OR KIND = '船舶 > タンカー'\nORDER BY KIND, IMAGE_TIME`,part:`DAYS_BETWEEN(LAG(IMAGE_TIME) OVER (PARTITION BY KIND ORDER BY IMAGE_TIME), IMAGE_TIME)`}],see:[`lag`,`days_between`]},{id:`howto_latest`,group:`抽出する`,name:`種別ごとに最新の 1 件を取り出す`,words:`最後の記録 直近 グループごとの最新 1 件ずつ`,short:`ROW_NUMBER で新しい順に番号を付け、1 番だけ残す`,examples:[{code:`WITH 順 AS (\n  SELECT *, ROW_NUMBER() OVER (PARTITION BY KIND ORDER BY IMAGE_TIME DESC, OBS_ID) AS 番号\n  ${v}\n)\nSELECT KIND, OBS_ID, IMAGE_TIME, ACTIVITY\nFROM 順\nWHERE 番号 = 1`}],see:[`row_number`,`min_max`,`with`]},{id:`howto_top`,group:`抽出する`,name:`上位 n 件を取り出す`,words:`ランキング トップ 5 多い順 大きい順 ベスト`,short:`ORDER BY 列 DESC LIMIT n`,examples:[{code:`SELECT KIND, LENGTH_M\n${v}\nORDER BY LENGTH_M DESC\nLIMIT 3`,part:`ORDER BY LENGTH_M DESC
LIMIT 3`}],see:[`order_by`,`limit`,`howto_latest`]},{id:`howto_duplicate`,group:`抽出する`,name:`重複を探す`,words:`二重 だぶり 同じ値 ダブリ`,short:`GROUP BY でまとめ、HAVING COUNT(*) > 1`,examples:[{title:`同じ画像に同じ種別が 2 件以上`,code:`SELECT IMAGE_ID, KIND, COUNT(*) AS 件数,\n       GROUP_CONCAT(OBS_ID, '、') AS 記録\n${v}\nGROUP BY IMAGE_ID, KIND\nHAVING COUNT(*) > 1`}],see:[`having`,`distinct`]},{id:`howto_missing`,group:`抽出する`,name:`他方の表にない行を探す`,words:`未登録 漏れ 差 存在しない 欠け NOT IN`,short:`NOT EXISTS で、一致する行がないもののみを残す`,examples:[{title:`評価のない画像`,code:`SELECT DISTINCT o.IMAGE_ID
FROM TBL_OBSERVATION AS o
WHERE NOT EXISTS (SELECT 1 FROM TBL_IMAGE_REVIEW AS r
                  WHERE r.IMAGE_ID = o.IMAGE_ID)`}],see:[`exists`,`left_join`,`except`]},{id:`howto_contains`,group:`抽出する`,name:`文字を含む行を探す`,words:`検索 キーワード 部分一致 備考`,short:`列 LIKE '%文字%'`,examples:[{code:`SELECT OBS_ID, NOTE\n${v}\nWHERE NOTE LIKE '%並ぶ%' OR NOTE LIKE '%岸壁%'`,part:`NOTE LIKE '%岸壁%'`}],see:[`like`,`instr`]},{id:`howto_area`,group:`位置で絞り込む`,name:`関心地域の中に絞り込む`,words:`港 範囲内 エリア AOI 地域ごと`,short:`IN_AOI(SHAPE, '地域の名前')`,examples:[{code:`SELECT KIND, COUNT(*) AS 件数\n${v}\nWHERE IN_AOI(SHAPE, '東京湾')\nGROUP BY KIND`,part:`IN_AOI(SHAPE, '東京湾')`}],see:[`in_aoi`,`st_intersects`]},{id:`howto_near`,group:`位置で絞り込む`,name:`ある地点に近い順に並べる`,words:`最寄り 近く 距離 以内 周辺`,short:`ST_NEAR で絞り込み、ST_DISTANCE_KM で並べる`,examples:[{code:`SELECT OBS_ID, KIND,\n       ROUND(ST_DISTANCE_KM(SHAPE, 'POINT (139.66 35.29)'), 1) AS 距離\n${v}\nWHERE ST_NEAR(SHAPE, 'POINT (139.66 35.29)', 20)\nORDER BY 距離`,part:`ST_NEAR(SHAPE, 'POINT (139.66 35.29)', 20)`}],see:[`st_near`,`st_distance_km`]},{id:`howto_join_text`,group:`結果の形を変える`,name:`複数の行の値を 1 つにまとめて並べる`,words:`カンマ区切り 一覧 連結 まとめて表示`,short:`GROUP_CONCAT(列, '、')`,examples:[{code:`SELECT SATELLITE, GROUP_CONCAT(OBS_ID, '、' ORDER BY OBS_ID) AS 記録\n${v}\nGROUP BY SATELLITE`,part:`GROUP_CONCAT(OBS_ID, '、' ORDER BY OBS_ID)`}],see:[`group_concat`]},{id:`howto_split`,group:`結果の形を変える`,name:`区切った文字を行に分ける`,words:`カンマ区切り 分割 展開 split 並びの列`,short:`JSON の配列に変換して JSON_EACH で行にする`,examples:[{title:`撮像依頼の衛星（「,」区切り）を 1 つずつ`,code:`SELECT r.REQ_ID, TRIM(j.value) AS 衛星
FROM TBL_IMAGING_REQUEST AS r,
     JSON_EACH('["' || REPLACE(r.SATELLITES, ',', '","') || '"]') AS j`,part:`JSON_EACH('["' || REPLACE(r.SATELLITES, ',', '","') || '"]') AS j`}],notes:[`値に " や改行が含まれる列では使用不可。`],see:[`json_each`,`replace`,`trim`]},{id:`howto_children`,group:`結果の形を変える`,name:`上位から下位まで順にたどる`,words:`階層 親子 木 再帰 地域の下 組織 CONNECT BY`,short:`WITH RECURSIVE で親から子へつなぐ`,examples:[{title:`東京湾の下の地域をすべて`,code:`WITH RECURSIVE 下(ID, 名前, 段) AS (
  SELECT NAMED_AREA_ID, NAME, 1 FROM TBL_NAMED_AREA WHERE NAME = '東京湾'
  UNION ALL
  SELECT a.NAMED_AREA_ID, a.NAME, 下.段 + 1
  FROM TBL_NAMED_AREA AS a JOIN 下 ON a.PARENT_ID = 下.ID
)
SELECT * FROM 下`}],see:[`recursive`,`ora_connect`]}],b=`FROM TBL_OBSERVATION`,x=[[`省略`,`現在`],[`日時`,`その時点`],[`分`,`現在の前後その分`],[`分, 日時`,`その日時の前後`],[`前の分, 後の分`,`現在の前・後の分数`],[`開始, 終了`,`その間（終了が日付のみならその日の終わりまで）`]],S=[{id:`days_between`,group:`日付と時刻`,name:`DAYS_BETWEEN・HOURS_BETWEEN・MINUTES_BETWEEN`,keys:[`DAYS_BETWEEN`,`HOURS_BETWEEN`,`MINUTES_BETWEEN`],words:`差 経過 日数 時間 分 何日 何時間 所要時間 引き算 DATEDIFF`,short:`2 つの日時の差を日・時間・分で返す（終了 − 開始）`,form:`DAYS_BETWEEN(開始, 終了)
HOURS_BETWEEN(開始, 終了)
MINUTES_BETWEEN(開始, 終了)`,args:[[`開始・終了`,`日時の列か、'2026-12-26 09:00:00' の形の文字`],[`返す値`,`小数。どちらかが日時でなければ NULL`]],examples:[{code:`SELECT HOURS_BETWEEN('2026-12-25 21:00:00',
                     '2026-12-26 09:30:00') AS 時間`},{title:`撮像から記録までの時間`,code:`SELECT OBS_ID,\n       ROUND(HOURS_BETWEEN(IMAGE_TIME, CREATED_AT), 1) AS 時間\n${b}\nORDER BY 時間 DESC\nLIMIT 3`,part:`HOURS_BETWEEN(IMAGE_TIME, CREATED_AT)`}],notes:["列どうしの引き算（`CREATED_AT - IMAGE_TIME`）は時間の差にならない。日時は文字のため、年の差（多くは 0）になる。"],oracle:`終了 - 開始（日数）。時間は * 24`,see:[`now`,`howto_interval`,`howto_delay`,`err_minus`]},{id:`now`,group:`日付と時刻`,name:`NOW`,keys:[`NOW`,`CURRENT_DATE`,`CURRENT_TIMESTAMP`],words:`今 現在 今日 日時`,short:`現在の日時`,form:`NOW()`,args:[[`返す値`,`'2026-12-26 09:30:00' の形の文字。時刻の表示（日本時間か UTC）の時刻`]],examples:[{title:`直近 30 日`,code:`SELECT OBS_ID, KIND, IMAGE_TIME\n${b}\nWHERE IMAGE_TIME >= DATE(NOW(), '-30 days')`,part:`IMAGE_TIME >= DATE(NOW(), '-30 days')`,varies:`実行した日時で変わる`}],notes:[`ダッシュボードでは、時刻に連動するパネルの NOW() は「ページの時刻」になる。`,`CURRENT_DATE・CURRENT_TIMESTAMP・DATE('now') は世界時（UTC）になる。NOW() を使う。`],see:[`date`,`days_between`,`howto_30days`,`board_clock`]},{id:`year_month`,group:`日付と時刻`,name:`YEAR・QUARTER・MONTH・DAY・HOUR・WEEKDAY`,keys:[`YEAR`,`QUARTER`,`MONTH`,`DAY`,`HOUR`,`WEEKDAY`,`EXTRACT`],words:`年 四半期 月 日 時 曜日 取り出す`,short:`日時から年・四半期・月・日・時・曜日を数で取り出す`,form:`YEAR(日時)
MONTH(日時)
WEEKDAY(日時)`,args:[[`QUARTER`,`1〜4（1〜3 月が 1）`],[`HOUR`,`0〜23`],[`WEEKDAY`,`月曜 1〜日曜 7`]],examples:[{code:`SELECT YEAR('2026-12-26 09:30:00') AS 年,
       QUARTER('2026-12-26 09:30:00') AS 四半期,
       MONTH('2026-12-26 09:30:00') AS 月,
       HOUR('2026-12-26 09:30:00') AS 時,
       WEEKDAY('2026-12-26 09:30:00') AS 曜日`,part:`MONTH(IMAGE_TIME)`}],notes:[`「2026-12」のように年と月を合わせて使うなら STRFTIME。`],oracle:`EXTRACT(MONTH FROM 日時)`,see:[`strftime`,`howto_season`,`howto_weekday`]},{id:`median`,group:`集計`,name:`MEDIAN`,keys:[`MEDIAN`],words:`中央値 真ん中`,short:`中央値を求める（極端な値の影響を受けにくい。平均の代わりに使用可能）`,form:`MEDIAN(列)`,examples:[{code:`SELECT MEDIAN(LENGTH_M) AS 中央値, ROUND(AVG(LENGTH_M), 1) AS 平均\n${b}`,part:`MEDIAN(LENGTH_M)`}],see:[`avg`,`percentile`]},{id:`stddev`,group:`集計`,name:`STDDEV`,keys:[`STDDEV`],words:`標準偏差 ばらつき 分散`,short:`標準偏差（標本）。2 件以上の値が必要`,form:`STDDEV(列)`,examples:[{code:`SELECT KIND, ROUND(STDDEV(LENGTH_M), 1) AS ばらつき\n${b}\nWHERE KIND LIKE '船舶%'\nGROUP BY KIND`,part:`STDDEV(LENGTH_M)`}],see:[`avg`,`median`]},{id:`in_aoi`,group:`位置と地域`,name:`IN_AOI`,keys:[`IN_AOI`],words:`関心地域 地域の中 範囲内 港 ポリゴン 地図で描いた形 エリア`,short:`位置が関心地域（AOI）に重なれば 1、重ならなければ 0`,form:`IN_AOI(SHAPE, 'AOI の並び')
IN_AOI(SHAPE, 'AOI の並び', km)
IN_AOI(経度, 緯度, 'AOI の並び')`,args:[[`AOI の並び`,`地域の名前・別名・管理番号を「、」か「,」で並べる。どれかに重なれば 1`],[`リスト:名前`,`管理番号リスト`],[`国:名前`,`その国の地域`],[`カテゴリー:名前`,`そのカテゴリーの地域`],[`個人:名前`,`自分の関心地域・地点`],[`POLYGON ((…))`,`地図で描いた形`],[`km`,`AOI の外側も、この距離まで対象にする`]],body:[`上位の地域を書くと、下の地域も含む。並びが空なら、すべて 1（絞り込まない）。`,`「AOI を選択」ボタンで、名前を選択するか地図で描いて入力するのが確実。`],examples:[{code:`SELECT OBS_ID, KIND\n${b}\nWHERE IN_AOI(SHAPE, '横須賀港')`,part:`IN_AOI(SHAPE, '横須賀港')`},{title:`周り 10 km まで`,code:`SELECT OBS_ID, KIND\n${b}\nWHERE IN_AOI(SHAPE, '横須賀港、木更津港', 10)`,part:`IN_AOI(SHAPE, '横須賀港、木更津港', 10)`}],notes:[`見つからない名前は、0 件にせずエラーとして表示する。`,`ArcGIS からは AOI の周りだけを読み込むため、行数の多い表でも速い。`],see:[`st_near`,`st_intersects`,`howto_area`]},{id:`st_intersects`,group:`位置と地域`,name:`ST_INTERSECTS`,keys:[`ST_INTERSECTS`],words:`重なる 交わる 空間結合 含まれる`,short:`2 つの形が重なれば 1、重ならなければ 0`,form:`ST_INTERSECTS(形, 形)`,args:[[`形`,`SHAPE の列か、'POINT (139.7 35.3)' の形の文字`],[`返す値`,`接するだけでも 1。形でなければ NULL`]],examples:[{title:`観測記録に地名を付ける`,code:`SELECT o.OBS_ID, a.NAME
FROM TBL_OBSERVATION AS o
JOIN TBL_NAMED_AREA AS a ON ST_INTERSECTS(a.SHAPE, o.SHAPE)
WHERE a.KIND = '港'
ORDER BY o.OBS_ID, a.NAME`,part:`ST_INTERSECTS(a.SHAPE, o.SHAPE)`}],notes:[`結合では、行の少ない側を先に読み込み、その形の周りだけを他方の表から読み込む。片方を期間・種類・名前で絞り込むほど速い。`,`LEFT JOIN の左の表と、NOT・OR の中の条件は、位置では絞り込まずに読み込む。`],oracle:`SDE.ST_INTERSECTS(形, 形) = 1`,see:[`in_aoi`,`st_near`]},{id:`st_near`,group:`位置と地域`,name:`ST_NEAR`,keys:[`ST_NEAR`],words:`近く 以内 周辺 半径 距離`,short:`2 つの形が n km 以内なら 1`,form:`ST_NEAR(形, 形, km)`,examples:[{title:`ある地点から 10 km 以内`,code:`SELECT OBS_ID, KIND\n${b}\nWHERE ST_NEAR(SHAPE, 'POINT (139.66 35.29)', 10)`,part:`ST_NEAR(SHAPE, 'POINT (139.66 35.29)', 10)`}],notes:[`km を数か :値 で指定すると、その範囲だけをサーバーから読み込む。km に列を指定すると、範囲が定まらないため、すべての行を読み込む。`],see:[`st_distance_km`,`in_aoi`,`howto_near`]},{id:`st_distance_km`,group:`位置と地域`,name:`ST_DISTANCE_KM`,keys:[`ST_DISTANCE_KM`],words:`距離 何キロ 離れ`,short:`2 つの形の最も近い地点どうしの距離（km。重なれば 0）`,form:`ST_DISTANCE_KM(形, 形)`,examples:[{code:`SELECT OBS_ID, ROUND(ST_DISTANCE_KM(SHAPE, 'POINT (139.66 35.29)'), 1) AS 距離\n${b}\nORDER BY 距離\nLIMIT 4`,part:`ST_DISTANCE_KM(SHAPE, 'POINT (139.66 35.29)')`}],notes:[`経度と緯度を平面に変換して測る。数百 km を超える距離は誤差が大きくなる。`],see:[`st_near`,`howto_near`]},{id:`sat_point`,group:`衛星`,name:`SAT_POINT・SAT_LAT・SAT_LON・SAT_ALT_KM`,keys:[`SAT_POINT`,`SAT_LAT`,`SAT_LON`,`SAT_ALT_KM`],words:`衛星の位置 直下点 緯度 経度 高度 TLE 軌道`,short:`TLE から、衛星の真下の点・緯度・経度・高度を求める`,form:`SAT_POINT(TLE1, TLE2, 日時)
SAT_LAT(TLE1, TLE2, 日時)
SAT_LON(TLE1, TLE2, 日時)
SAT_ALT_KM(TLE1, TLE2, 日時)`,args:[[`TLE1・TLE2`,`衛星カタログの TLE_LINE1・TLE_LINE2`],[`日時`,`省略すると現在の日時`],[`返す値`,`SAT_POINT は形（地図に表示可能）。TLE の読み込みに失敗すると NULL`]],examples:[{code:`SELECT SAT_NAME,
       ROUND(SAT_LAT(TLE_LINE1, TLE_LINE2, '2026-10-08 09:00:00'), 1) AS 緯度,
       ROUND(SAT_LON(TLE_LINE1, TLE_LINE2, '2026-10-08 09:00:00'), 1) AS 経度,
       ROUND(SAT_ALT_KM(TLE_LINE1, TLE_LINE2, '2026-10-08 09:00:00')) AS 高度
FROM TBL_SATELLITE`,part:`SAT_POINT(TLE_LINE1, TLE_LINE2)`},{title:`地図に現在の位置を表示する`,code:`SELECT SAT_NAME, SAT_POINT(TLE_LINE1, TLE_LINE2) AS SHAPE
FROM TBL_SATELLITE`,varies:`実行した日時で変わる`}],see:[`sat_track`,`sat_reach`,`sat_epoch`]},{id:`sat_track`,group:`衛星`,name:`SAT_TRACK`,keys:[`SAT_TRACK`],words:`地上軌跡 軌道 通り道 線`,short:`衛星が通過する地上の線（省略すると現在の前後 15 分）`,form:`SAT_TRACK(TLE1, TLE2)
SAT_TRACK(TLE1, TLE2, 時間の指定…)`,args:x,examples:[{title:`これから 60 分の軌道`,code:`SELECT SAT_NAME, SAT_TRACK(TLE_LINE1, TLE_LINE2, 0, 60) AS SHAPE
FROM TBL_SATELLITE`,part:`SAT_TRACK(TLE_LINE1, TLE_LINE2, 0, 60)`,varies:`実行した日時で変わる`}],see:[`sat_point`,`sat_reach`]},{id:`sat_reach`,group:`衛星`,name:`SAT_REACH`,keys:[`SAT_REACH`],words:`撮像可能な範囲 見える範囲 衛星パス カバー`,short:`衛星が撮像可能な範囲（衛星パスと同じ計算）`,form:`SAT_REACH(衛星名)
SAT_REACH(衛星名, 時間の指定…)`,args:x,body:[`時点を指定するとその瞬間の範囲、期間を指定するとその間の範囲の合計になる。衛星の諸元は衛星カタログから取得する。`],examples:[{title:`今日 1 日の範囲`,code:`SELECT SAT_NAME, SAT_REACH(SAT_NAME, DATE(NOW()), DATE(NOW())) AS SHAPE
FROM TBL_SATELLITE
WHERE SAT_NAME = 'OPT-X1'`,part:`SAT_REACH(SAT_NAME, DATE(NOW()), DATE(NOW()))`,varies:`実行した日時で変わる`}],notes:[`期間は 7 日まで。`],see:[`sat_track`,`sat_point`]},{id:`sat_epoch`,group:`衛星`,name:`SAT_EPOCH`,keys:[`SAT_EPOCH`],words:`TLE の日時 元期 古い TLE 更新`,short:`TLE の基準の日時（元期）。TLE の古さを調べる`,form:`SAT_EPOCH(TLE1)`,examples:[{code:`SELECT SAT_NAME, SAT_EPOCH(TLE_LINE1) AS 元期,
       ROUND(DAYS_BETWEEN(SAT_EPOCH(TLE_LINE1), '2026-10-10')) AS 経過日数
FROM TBL_SATELLITE`,part:`SAT_EPOCH(TLE_LINE1)`}],see:[`sat_point`]},{id:`sat_series`,group:`衛星`,name:`SAT_SERIES`,keys:[`SAT_SERIES`],words:`衛星シリーズ 別名`,short:`衛星名から、衛星カタログのシリーズ名を取得する`,form:`SAT_SERIES(衛星名)`,examples:[{code:`SELECT SAT_SERIES(SATELLITE) AS シリーズ, COUNT(*) AS 件数\n${b}\nGROUP BY 1`,part:`SAT_SERIES(SATELLITE)`}],notes:[`ダッシュボードが衛星カタログを読み込んだ後に使用可能。カタログにない名前は NULL。`],see:[`name_key`]},{id:`cloud_cover`,group:`雲量`,name:`CLOUD_COVER`,keys:[`CLOUD_COVER`],words:`雲 天気 予報 晴れ 曇り`,short:`地点の雲量の予報（0〜100 %）`,form:`CLOUD_COVER(SHAPE)
CLOUD_COVER(SHAPE, 日時)
CLOUD_COVER(経度, 緯度, 日時)`,args:[[`日時`,`省略すると現在の日時。日付のみなら 9・12・15 時の平均`],[`返す値`,`0〜100 の数。予報のない日時は NULL`]],examples:[{title:`地名ごとの明日の雲量`,code:`SELECT NAME, CLOUD_COVER(SHAPE, DATE(NOW(), '+1 day')) AS 雲量
FROM TBL_NAMED_AREA
WHERE KIND = '港'`,part:`CLOUD_COVER(SHAPE)`,varies:`予報で変わる`}],notes:[`初めて使う地点と日時は、予報を読み込んだ後に再計算する。読み込みが終わるまで空になる。`],see:[`cloud_icon`,`sun_elevation`]},{id:`cloud_icon`,group:`雲量`,name:`CLOUD_ICON`,keys:[`CLOUD_ICON`],words:`天気の絵 マーク 絵文字 晴れ`,short:`雲量を天気のアイコンにする`,form:`CLOUD_ICON(雲量)`,examples:[{code:`SELECT CLOUD_ICON(10) AS "10 %", CLOUD_ICON(40) AS "40 %",
       CLOUD_ICON(70) AS "70 %", CLOUD_ICON(95) AS "95 %"`,part:`CLOUD_ICON(CLOUD_COVER(SHAPE))`}],notes:[`ダッシュボードでは「設定…」の「天気アイコン」で、段階の区切りとアイコンを変更可能。`],see:[`cloud_cover`]},{id:`sun_elevation`,group:`太陽`,name:`SUN_ELEVATION`,keys:[`SUN_ELEVATION`],words:`太陽高度 日照 昼 夜 日の出 日の入り 南中 明るさ 影`,short:`地点の太陽高度（度。夜は負の数）`,form:`SUN_ELEVATION(SHAPE)
SUN_ELEVATION(SHAPE, 日時)
SUN_ELEVATION(経度, 緯度, 日時)`,args:[[`日時`,`省略すると現在の日時。日付のみなら、その日に太陽が最も高くなるとき（南中）の値`],[`返す値`,`度の数。場所や日時が空なら NULL`]],examples:[{title:`撮像したときの太陽高度`,code:`SELECT DISTINCT IMAGE_ID, SATELLITE, IMAGE_TIME,\n       ROUND(SUN_ELEVATION(SHAPE, IMAGE_TIME)) AS 太陽高度\n${b}\nORDER BY 太陽高度 DESC`,part:`SUN_ELEVATION(SHAPE, IMAGE_TIME)`},{title:`冬至と夏至の南中`,code:`SELECT SUN_ELEVATION(139.8, 35.7, '2026-12-22') AS 冬至,
       SUN_ELEVATION(139.8, 35.7, '2026-06-21') AS 夏至`,part:`SUN_ELEVATION(SHAPE)`}],notes:[`地球の丸みだけで計算する。山や建物の影と、大気の屈折は考慮しない。`,`面や線は、範囲の中心の値。`,`ダッシュボードの地図では、編集の「日照域を重ねる」で昼と夜を塗り分け可能。`],see:[`cloud_cover`,`sat_reach`]},{id:`path_head`,group:`名前と分類`,name:`PATH_HEAD`,keys:[`PATH_HEAD`],words:`大分類 分類の道筋 階層 上の段 種別`,short:`分類の階層（船舶 > 貨物船 > …）の、上から n 段を取り出す`,form:`PATH_HEAD(分類の階層, 段数)`,examples:[{title:`大分類ごとの件数`,code:`SELECT PATH_HEAD(KIND, 1) AS 大分類, COUNT(*) AS 件数\n${b}\nGROUP BY 1\nORDER BY 2 DESC`,part:`PATH_HEAD(KIND, 1)`}],see:[`substr`,`group_by`]},{id:`name_key`,group:`名前と分類`,name:`NAME_KEY・NAME_IN_LIST`,keys:[`NAME_KEY`,`NAME_IN_LIST`],words:`表記ゆれ 衛星名 全角 半角 別名 名寄せ`,short:`名前の表記の違い（記号・全角・大文字）をそろえて比較する`,form:`NAME_KEY(名前)
NAME_IN_LIST(名前, '名前の並び')`,args:[[`NAME_KEY`,`比較用の形に変換する`],[`NAME_IN_LIST`,`「,」区切りの並びのどれかと同じなら 1`]],examples:[{code:`SELECT NAME_KEY('WorldView-3') = NAME_KEY('ＷＯＲＬＤＶＩＥＷ 3') AS 同じ,
       NAME_IN_LIST('OPT X1', 'OPT-X1, SAR-Y1') AS 並びにある`,part:`NAME_KEY(SATELLITE)`}],see:[`sat_series`,`upper_lower`,`name_similar`]},{id:`name_similar`,group:`名前と分類`,name:`NAME_SIMILAR`,keys:[`NAME_SIMILAR`],words:`似た名前 類似 重複 表記ゆれ あいまい 棚卸し 近い`,short:`2 つの名前がどれだけ似ているか（0〜100）`,form:`NAME_SIMILAR(名前, 名前)`,args:[[`返す値`,`100 は表記の違いのみ（かなの種類・長音・全角半角）。60 以上が「似た名前」の目安`]],body:[`並んだ 2 文字の組の重なりで比較する。英数字の違う名前（C-130H と C-130J）と、かな以外の 1 字だけの違い（大型船 と 小型船）は、別の言葉として 0。`],examples:[{code:`SELECT NAME_SIMILAR('コンテナ船', 'コンテナー船') AS 長音だけ,
       NAME_SIMILAR('大型トラック', 'トラック（大型）') AS 並びの違い,
       NAME_SIMILAR('大型船', '小型船') AS 別の言葉`,part:`NAME_SIMILAR(OBJECT_NAME, '名前')`}],notes:[`意味が同じでも文字の異なる名前（給油 と 燃料補給）は検出の対象外。`],see:[`name_key`]},{id:`level_name`,group:`機密区分`,name:`LEVEL_NAME・CATEGORY_NAME・HAS_CATEGORY`,keys:[`LEVEL_NAME`,`CATEGORY_NAME`,`HAS_CATEGORY`],words:`機密 区分 秘密 レベル 情報の種類 英語 符号`,short:`機密区分・情報の種類の名前、その種類が付いているか`,form:`LEVEL_NAME(SECURITY_LEVEL)
LEVEL_NAME(SECURITY_LEVEL, 'en')
CATEGORY_NAME(SECURITY_CATEGORY)
HAS_CATEGORY(SECURITY_CATEGORY, '種類')`,args:[[`省略`,`日本語の名前`],[`'en'`,`英語の名前`],[`'code'`,`符号`],[`HAS_CATEGORY`,`付いていれば 1、なければ 0`]],body:["区分の一覧は設定ファイルの `classification` から取得する。一覧にない値はそのまま返す。"],examples:[{code:`SELECT LEVEL_NAME(SECURITY_LEVEL) AS 区分, COUNT(*) AS 件数\n${b}\nGROUP BY 1`,part:`LEVEL_NAME(SECURITY_LEVEL)`,varies:`設定ファイルの区分で変わる`}]}],C=`FROM TBL_OBSERVATION`,w=[{id:`ora_nvl`,group:`空の値`,name:`NVL・NVL2`,keys:[`NVL`,`NVL2`],words:`空なら 代わりの値`,short:`NVL は COALESCE、NVL2 は IIF(… IS NOT NULL, …)`,form:`NVL(値, 代わり)　→　COALESCE(値, 代わり)
NVL2(値, あれば, なければ)　→　IIF(値 IS NOT NULL, あれば, なければ)`,examples:[{code:`SELECT OBS_ID, COALESCE(NOTE, '（なし）') AS 備考,\n       IIF(NOTE IS NOT NULL, 'あり', 'なし') AS 有無\n${C}\nLIMIT 2`,part:`COALESCE(NOTE, '')`}],see:[`coalesce`,`iif`]},{id:`ora_empty`,group:`空の値`,name:`空の文字と NULL`,words:`'' 空文字`,short:`Oracle は '' を NULL とみなす。このページでは別の値`,body:["Oracle から読んだ列の空は NULL になる。`列 = ''` ではなく `列 IS NULL` で調べる。","`||` で連結するとき、Oracle は NULL を空として扱うが、このページでは全体が NULL になる。CONCAT を使う。"],examples:[{code:`SELECT '' IS NULL AS 空の文字, NULL IS NULL AS ヌル,
       'A' || NULL AS つなぐ, CONCAT('A', NULL) AS CONCAT`}],see:[`is_null`,`concat`]},{id:`ora_nulls_order`,group:`空の値`,name:`NULL の並び順`,words:`ORDER BY 昇順 降順 空が先頭`,short:`Oracle は NULL が最大、このページでは最小`,form:`ORDER BY 列 ASC NULLS LAST　（Oracle の昇順と同じ）
ORDER BY 列 DESC NULLS FIRST　（Oracle の降順と同じ）`,see:[`order_by`]},{id:`ora_decode`,group:`空の値`,name:`DECODE`,keys:[`DECODE`],words:`読み替え 場合分け`,short:`CASE 列 WHEN 値 THEN … END に読み替える`,form:`DECODE(列, 値1, 結果1, 値2, 結果2, その他)
　→　CASE 列 WHEN 値1 THEN 結果1 WHEN 値2 THEN 結果2 ELSE その他 END`,examples:[{code:`SELECT ACTIVITY,\n       CASE ACTIVITY WHEN '停泊' THEN '止まる' WHEN '航行' THEN '動く' ELSE 'その他' END AS 動き\n${C}\nLIMIT 3`,part:`CASE ACTIVITY WHEN '停泊' THEN '止まる' ELSE 'その他' END`}],see:[`case`]},{id:`ora_sysdate`,group:`日付と時刻`,name:`SYSDATE・SYSTIMESTAMP`,keys:[`SYSDATE`,`SYSTIMESTAMP`],words:`今 今日 現在`,short:`NOW()。今日の日付は DATE(NOW())`,form:`SYSDATE　→　NOW()
TRUNC(SYSDATE)　→　DATE(NOW())
SYSDATE - 30　→　DATE(NOW(), '-30 days')`,examples:[{code:`SELECT COUNT(*) AS 件数\n${C}\nWHERE IMAGE_TIME >= DATE(NOW(), '-30 days')`,part:`DATE(NOW(), '-30 days')`,varies:`実行した日時で変わる`}],see:[`now`,`date`]},{id:`ora_to_char_date`,group:`日付と時刻`,name:`TO_CHAR（日時）`,keys:[`TO_CHAR`],words:`書式 年月 日付の形`,short:`STRFTIME('書式', 日時)。書式が先`,args:[[`'YYYY-MM-DD'`,`'%Y-%m-%d'、または DATE(日時)`],[`'YYYY-MM'`,`'%Y-%m'`],[`'YYYYMMDD'`,`'%Y%m%d'`],[`'HH24:MI:SS'`,`'%H:%M:%S'`],[`'D'`,`WEEKDAY(日時)（月曜 1〜日曜 7）`],[`'IW'`,`'%V'`],[`'Q'`,`QUARTER(日時)`]],examples:[{code:`SELECT STRFTIME('%Y%m%d', '2026-12-26 09:30:00') AS 日付,
       STRFTIME('%H:%M', '2026-12-26 09:30:00') AS 時刻`,part:`STRFTIME('%Y-%m-%d', IMAGE_TIME)`}],notes:[`数を文字にする TO_CHAR は PRINTF に読み替える。`],see:[`strftime`,`ora_to_char_number`]},{id:`ora_date`,group:`日付と時刻`,name:`TO_DATE・DATE '…'・TIMESTAMP '…'`,keys:[`TO_DATE`,`TO_TIMESTAMP`],words:`日付リテラル 日付の定数 文字から日付`,short:`変換は不要。'2026-12-26' と文字で書く`,form:`DATE '2026-12-26'　→　'2026-12-26'
TO_DATE('2026-12-26 09:30', 'YYYY-MM-DD HH24:MI')　→　'2026-12-26 09:30:00'`,examples:[{code:`SELECT OBS_ID, IMAGE_TIME\n${C}\nWHERE IMAGE_TIME >= '2026-12-20'`,part:`IMAGE_TIME >= '2026-12-20'`}],notes:[`「/」区切り（2026/12/26）では比較不可。必ず「-」で区切り、月と日は 2 桁で書く。`,"表の「読み込み条件」の欄は Oracle の書き方のまま `DATE '2026-12-26'` と書く。"],see:[`date_text`,`read_condition`]},{id:`ora_trunc`,group:`日付と時刻`,name:`TRUNC（日時）`,words:`日付だけ 月初 切り捨て`,short:`DATE(日時)。月の初日は DATE(日時, 'start of month')`,form:`TRUNC(日時)　→　DATE(日時)
TRUNC(日時, 'MM')　→　DATE(日時, 'start of month')
TRUNC(日時, 'YYYY')　→　DATE(日時, 'start of year')`,examples:[{code:`SELECT DATE('2026-12-26 09:30:00') AS 日,
       DATE('2026-12-26 09:30:00', 'start of month') AS 月初`,part:`DATE(IMAGE_TIME, 'start of month')`}],see:[`date`,`floor`]},{id:`ora_add_months`,group:`日付と時刻`,name:`ADD_MONTHS・LAST_DAY・日時 + 1`,keys:[`ADD_MONTHS`,`LAST_DAY`,`NEXT_DAY`,`MONTHS_BETWEEN`,`INTERVAL`,`NUMTODSINTERVAL`],words:`足す 引く 月末 翌月 何か月後`,short:`DATE・DATETIME の修飾子で加算・減算する`,form:`日時 + 1　→　DATETIME(日時, '+1 day')
日時 + 6/24　→　DATETIME(日時, '+6 hours')
ADD_MONTHS(日時, 1)　→　DATETIME(日時, '+1 month', 'floor')
LAST_DAY(日時)　→　DATE(日時, 'start of month', '+1 month', '-1 day')`,examples:[{code:`SELECT DATETIME('2026-12-26 09:30:00', '+6 hours') AS 六時間後,
       DATE('2026-01-31', '+1 month', 'floor') AS 翌月`,part:`DATETIME(IMAGE_TIME, '+6 hours')`}],see:[`date`,`days_between`]},{id:`ora_minus_date`,group:`日付と時刻`,name:`日時の引き算`,words:`差 日数 時間`,short:`DAYS_BETWEEN(開始, 終了)。引き算では計算不可`,form:`終了 - 開始　→　DAYS_BETWEEN(開始, 終了)
(終了 - 開始) * 24　→　HOURS_BETWEEN(開始, 終了)
(終了 - 開始) * 1440　→　MINUTES_BETWEEN(開始, 終了)`,see:[`days_between`,`err_minus`]},{id:`ora_rownum`,group:`行の選択`,name:`ROWNUM・FETCH FIRST`,keys:[`ROWNUM`,`FETCH`,`TOP`],words:`先頭 n 件 上位 ページ`,short:`LIMIT n に読み替える`,form:`WHERE ROWNUM <= 10　→　LIMIT 10
OFFSET 20 ROWS FETCH NEXT 10 ROWS ONLY　→　LIMIT 10 OFFSET 20`,examples:[{code:`SELECT OBS_ID, KIND\n${C}\nORDER BY IMAGE_TIME DESC, OBS_ID\nLIMIT 2`,part:`LIMIT 10`}],see:[`limit`,`row_number`]},{id:`ora_dual`,group:`行の選択`,name:`DUAL`,keys:[`DUAL`],words:`表なし 値だけ`,short:`FROM を省略可`,form:`SELECT 式 FROM DUAL　→　SELECT 式`,examples:[{code:`SELECT 180 * 3.28 AS 長さ_ft`}],see:[`select`]},{id:`ora_plus`,group:`行の選択`,name:`(+)（外部結合）`,keys:[`(+)`],words:`外部結合 LEFT JOIN 古い書き方`,short:`LEFT JOIN に読み替える`,form:`FROM a, b WHERE a.列 = b.列(+)
　→　FROM a LEFT JOIN b ON a.列 = b.列`,see:[`left_join`]},{id:`ora_minus`,group:`行の選択`,name:`MINUS`,keys:[`MINUS`],words:`差集合`,short:`EXCEPT に読み替える`,see:[`except`,`howto_missing`]},{id:`ora_connect`,group:`行の選択`,name:`CONNECT BY・LEVEL`,keys:[`CONNECT`,`CONNECT BY`,`LEVEL`,`PRIOR`],words:`階層 連番 親子`,short:`WITH RECURSIVE に読み替える`,form:`SELECT LEVEL FROM DUAL CONNECT BY LEVEL <= 5
　→　WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 5) SELECT i FROM n`,examples:[{code:`WITH RECURSIVE n(i) AS (
  SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 3
)
SELECT i FROM n`}],see:[`recursive`,`howto_children`]},{id:`ora_listagg`,group:`文字と数`,name:`LISTAGG`,keys:[`LISTAGG`,`WITHIN`],words:`連結 並べる`,short:`GROUP_CONCAT(列, '区切り' ORDER BY 列)`,form:`LISTAGG(列, '、') WITHIN GROUP (ORDER BY 列)
　→　GROUP_CONCAT(列, '、' ORDER BY 列)`,see:[`group_concat`]},{id:`ora_to_char_number`,group:`文字と数`,name:`TO_CHAR（数）・TO_NUMBER・LPAD`,keys:[`TO_NUMBER`,`LPAD`,`RPAD`],words:`0 埋め 桁区切り 数値に変換`,short:`PRINTF('書式', 数)、CAST(文字 AS REAL)`,form:`TO_CHAR(数, 'FM999,990')　→　PRINTF('%,d', 数)
LPAD(数, 5, '0')　→　PRINTF('%05d', 数)
TO_NUMBER(文字)　→　CAST(文字 AS REAL)`,examples:[{code:`SELECT PRINTF('%,d', 1234567) AS 桁区切り, PRINTF('%05d', 42) AS 埋める,
       CAST('12.5' AS REAL) AS 数`,part:`PRINTF('%05d', QUANTITY)`}],see:[`printf`,`cast`]},{id:`ora_regexp`,group:`文字と数`,name:`REGEXP_LIKE・REGEXP_SUBSTR`,keys:[`REGEXP`,`REGEXP_LIKE`,`REGEXP_SUBSTR`,`REGEXP_REPLACE`,`REGEXP_INSTR`,`REGEXP_COUNT`],words:`正規表現`,short:`正規表現は使用不可。LIKE・GLOB・SUBSTR に読み替える`,form:`REGEXP_LIKE(列, '^IMG-[0-9]')　→　列 GLOB 'IMG-[0-9]*'
REGEXP_LIKE(列, 'A|B')　→　列 LIKE '%A%' OR 列 LIKE '%B%'`,see:[`glob`,`like`,`substr`]},{id:`ora_greatest`,group:`文字と数`,name:`GREATEST・LEAST`,keys:[`GREATEST`,`LEAST`],words:`大きいほう 小さいほう`,short:`MAX(値, 値)・MIN(値, 値) に読み替える`,examples:[{code:`SELECT MAX(3, 8) AS 大きいほう, MIN(3, 8) AS 小さいほう`}],see:[`min_max`]},{id:`ora_divide`,group:`文字と数`,name:`整数の割り算`,words:`7 / 2 小数 切り捨て`,short:`このページでは整数どうしの割り算が切り捨てになる`,examples:[{code:`SELECT 7 / 2 AS このページ, 7 * 1.0 / 2 AS Oracleと同じ`}],see:[`divide`]},{id:`ora_sde`,group:`位置`,name:`SDE.ST_ の関数`,keys:[`ST_WITHIN`,`ST_CONTAINS`,`ST_DISTANCE`,`ST_BUFFER`,`ST_ASTEXT`,`ST_X`,`ST_Y`,`ST_AREA`],words:`空間 形状 バッファ 含む`,short:`ST_INTERSECTS・ST_NEAR・ST_DISTANCE_KM・IN_AOI の 4 つに読み替える`,form:`SDE.ST_INTERSECTS(a, b) = 1　→　ST_INTERSECTS(a, b)
SDE.ST_DISTANCE(a, b, 'kilometer')　→　ST_DISTANCE_KM(a, b)
SDE.ST_WITHIN(a, SDE.ST_BUFFER(b, …)) = 1　→　ST_NEAR(a, b, km)`,body:["SHAPE は WKT（`POINT (139.7 35.3)` の形の文字）で入る。ST_ASTEXT は不要。"],see:[`st_intersects`,`st_near`,`in_aoi`]},{id:`ora_write`,group:`使用不可の文`,name:`UPDATE・INSERT・MERGE・PL/SQL`,keys:[`UPDATE`,`INSERT`,`DELETE`,`MERGE`,`BEGIN`,`DECLARE`,`CREATE`,`DROP`,`ALTER`],words:`書き込み 更新 登録 削除 手続き`,short:`読み取り専用。書き換えの文は実行しない`,body:[`途中の結果を残すには、WITH で段階に分けるか、「作業データ」に保存する。`,`MIKAGE の記録を変更するときは、QGIS の MIKAGE かダッシュボードの入力の部品を使う。`],see:[`with`,`err_readonly`]}],T=[{id:`first`,group:`基本`,name:`SQL の基本の形`,keys:[`SQL`],words:`入門 初めて 書き始め`,short:`SELECT 列 FROM 表 WHERE 条件 の順に書く`,form:`SELECT 列, …
FROM 表
WHERE 条件
GROUP BY まとめる列
HAVING まとめた後の条件
ORDER BY 並べる列
LIMIT 行数`,body:[`SELECT と FROM 以外は省略可。書く順は上のとおり。`,`SELECT・select のような大文字と小文字は区別しない。改行と空白は、語の間ならどこに入れても可。`,`実行は Ctrl+Enter。読み取り専用のため、どんな文を試しても表は変わらない。`],examples:[{code:`SELECT KIND, IMAGE_TIME
FROM TBL_OBSERVATION
WHERE ACTIVITY = '停泊'
ORDER BY IMAGE_TIME DESC
LIMIT 3`}],see:[`select`,`where`,`group_by`,`order_by`,`values_text`]},{id:`values_text`,group:`基本`,name:`値と名前の書き方`,words:`引用符 シングルクォート ダブルクォート 文字列 リテラル 日本語の列名`,short:`文字は ' で囲み、数はそのまま、列の名前は囲まないか " で囲む`,args:[[`文字`,`'停泊' のように ' で囲む。中の ' は '' と 2 つ書く`],[`数`,`180、0.5、-3`],[`日時`,`'2026-12-26 09:30:00' の形の文字。日付だけなら '2026-12-26'`],[`空の値`,`NULL（囲まない）`],[`列・表の名前`,`IMAGE_TIME、件数。空白や記号を含む名前は "登録までの時間（h）" のように " で囲む`]],examples:[{code:`SELECT '停泊' AS 文字, 180 AS 数, '2026-12-26' AS 日付,
       'It''s' AS 引用符, NULL AS "空の値"`}],notes:[`全角の ’ ” と全角の空白は使用不可。半角で書く。`],see:[`date_text`,`is_null`,`err_token`]},{id:`date_text`,group:`基本`,name:`日時の持ち方`,words:`日付 時刻 日本時間 UTC タイムゾーン 時差 型`,short:`日時は「2026-12-26 09:30:00」の形の文字`,body:["ページの中の日時は、すべて `YYYY-MM-DD HH:MM:SS` の文字。文字の順と時の順が同じため、`>=` や `ORDER BY` はそのまま使用可能。",`時刻は、MIKAGE の個人設定「時刻の表示」（日本時間か UTC）に合わせた値になる。`,`差は引き算ではなく DAYS_BETWEEN・HOURS_BETWEEN・MINUTES_BETWEEN で求める。年・月・日だけ取り出すときは YEAR・MONTH・DAY か STRFTIME。`],examples:[{code:`SELECT KIND, IMAGE_TIME
FROM TBL_OBSERVATION
WHERE IMAGE_TIME >= '2026-12-01'
ORDER BY IMAGE_TIME`,part:`IMAGE_TIME >= '2026-12-01'`}],notes:["`IMAGE_TIME <= '2026-12-26'` は 12/26 の 0 時までになる。その日を含めるなら `IMAGE_TIME < '2026-12-27'` と書く。"],oracle:`DATE・TIMESTAMP 型。DATE '2026-12-26' と書く`,see:[`days_between`,`strftime`,`now`,`howto_between`,`ora_date`]},{id:`parameter`,group:`基本`,name:`:名前（実行時に入力する値）`,keys:[`:`],words:`パラメーター バインド変数 変数 共通の条件 コロン`,short:`:名前 と書いた箇所に、実行時の値を入れる`,form:`WHERE 列 = :名前`,body:[`「SQL・地図」の画面では、入力欄の下に値の欄が表示される。ダッシュボードでは、上の欄の「共通の条件」になる。`,`値は文字として扱う。' で囲まない。`],examples:[{code:`SELECT OBS_ID, KIND
FROM TBL_OBSERVATION
WHERE ACTIVITY = :活動`,part:`ACTIVITY = :活動`,values:{活動:`航行`}}],see:[`board_parameter`,`err_value`]},{id:`tables`,group:`基本`,name:`使用可能な表`,words:`テーブル 一覧 列の名前 TBL VW ビュー RECORDS LINKS 作業データ`,short:`画面の左の一覧にある表と、WITH で作る表`,args:[[`設定ファイルの表`,`TBL_ で始まる MIKAGE の表。▸ で列の一覧`],[`その他の表`,`設定ファイルの analysisTables に書いた表とビュー`],[`このページの表`,`RECORDS（ネットワーク図の点）、LINKS（線）、開いた作業データの表`],[`ダッシュボードのデータ`,`ダッシュボードの中のみ。「データ…」で付けた名前`]],body:[`表は、実行のときに必要な列と行だけを ArcGIS から読み込む。どの表を何行読み込むかは「読み込み計画」で確認する。`],notes:[`1 つの表から読み込む行数には上限がある（標準は 100,000 行）。超えると中止するため、WHERE で期間などを絞り込む。`],see:[`board_data`,`err_table`,`err_limit`,`read_condition`]},{id:`read_condition`,group:`基本`,name:`読み込み条件と WHERE の違い`,words:`サーバー側 絞り込み where句 ArcGIS`,short:`読み込み条件は ArcGIS（Oracle）の書き方、WHERE はこのリファレンスの書き方`,body:["左の表の一覧の「読み込み条件」は、ArcGIS へそのまま送る条件。`CREATED_DATE >= DATE '2026-11-01'` のように Oracle の書き方で書く。",`SQL の WHERE は、送信可能な条件を自動でサーバーの書き方に変換して送る。通常は WHERE だけで十分。`],see:[`where`,`tables`,`ora_date`]},{id:`sample`,group:`見本のデータ`,name:`例で使う見本の表`,words:`サンプル 見本`,short:`このリファレンスの例の結果は、小さな見本の表で計算したもの`,body:[`例の文は実際の表でもそのまま実行可能。結果は実際のデータに応じて変わる。見本の表の内容は次のとおり。`],examples:[{title:`TBL_OBSERVATION（観測記録）`,code:`SELECT OBS_ID, IMAGE_ID, KIND, ACTIVITY, QUANTITY, LENGTH_M
FROM TBL_OBSERVATION`},{title:`日時・記録者・備考`,code:`SELECT OBS_ID, IMAGE_TIME, CREATED_AT, OBSERVER, NOTE
FROM TBL_OBSERVATION`},{title:`TBL_IMAGE_REVIEW（画像の評価）`,code:`SELECT IMAGE_ID, SATELLITE, RATING, VISIBLE_PCT
FROM TBL_IMAGE_REVIEW`},{title:`TBL_NAMED_AREA（地名）`,code:`SELECT NAMED_AREA_ID, NAME, KIND, PARENT_ID, PRIORITY
FROM TBL_NAMED_AREA`},{title:`TBL_IMAGING_REQUEST（撮像依頼）`,code:`SELECT REQ_ID, REQ_NAME, STATUS, SATELLITES, START_AT
FROM TBL_IMAGING_REQUEST`}]}],E=[{id:`select`,group:`取り出す`,name:`SELECT`,keys:[`SELECT`],words:`列を選ぶ 取り出す アスタリスク すべての列`,short:`取り出す列や計算を指定する`,form:`SELECT 列, 式 AS 名前, …
FROM 表`,body:["`*` はすべての列。必要な列だけ書くと、サーバーから読み込む量も減る。",`表を使わずに、値や関数のみの SELECT で試すことも可能。`],examples:[{code:`SELECT KIND, LENGTH_M, ROUND(LENGTH_M * 3.28, 1) AS 長さ_ft
FROM TBL_OBSERVATION
LIMIT 2`}],see:[`as`,`distinct`,`from`,`case`]},{id:`as`,group:`取り出す`,name:`AS（名前を付ける）`,keys:[`AS`],words:`別名 エイリアス 列名を変える 日本語の列名`,short:`列・計算・表に名前を付ける`,form:`式 AS 名前
表 AS 別名`,body:[`付けた名前は、結果の見出しとグラフの項目になる。日本語も使用可能。`,"表の別名は、結合のときに `o.KIND` のように列の前に付ける。AS は省略可。"],examples:[{code:`SELECT o.KIND AS 種別, o.LENGTH_M AS "長さ (m)"
FROM TBL_OBSERVATION AS o
LIMIT 2`,part:`AS 名前`}],notes:[`空白や記号を含む名前は " で囲む。`],see:[`select`,`join`]},{id:`distinct`,group:`取り出す`,name:`DISTINCT`,keys:[`DISTINCT`],words:`重複を除く 種類の一覧 ユニーク`,short:`同じ行を 1 つにまとめる`,form:`SELECT DISTINCT 列, … FROM 表
COUNT(DISTINCT 列)`,examples:[{title:`種別の一覧`,code:`SELECT DISTINCT KIND
FROM TBL_OBSERVATION
ORDER BY KIND`},{title:`画像の数`,code:`SELECT COUNT(DISTINCT IMAGE_ID) AS 画像の数
FROM TBL_OBSERVATION`,part:`COUNT(DISTINCT IMAGE_ID)`}],see:[`group_by`,`count`,`howto_duplicate`]},{id:`from`,group:`取り出す`,name:`FROM`,keys:[`FROM`],words:`表 テーブル`,short:`読み込む表を指定する`,form:`FROM 表
FROM 表 AS 別名
FROM (SELECT …) AS 別名`,examples:[{code:`SELECT COUNT(*) AS 件数
FROM TBL_OBSERVATION`}],see:[`tables`,`join`,`subquery`,`with`]},{id:`where`,group:`絞り込み・集計・並べ替え`,name:`WHERE`,keys:[`WHERE`],words:`条件 絞り込み フィルター`,short:`条件に合う行だけに絞り込む`,form:`WHERE 条件 AND 条件`,body:[`サーバーで判断可能な条件は ArcGIS へ送るため、読み込む行数が減って速くなる。`,`集計した結果（COUNT など）で絞り込むときは HAVING を使う。`],examples:[{code:`SELECT OBS_ID, KIND, LENGTH_M
FROM TBL_OBSERVATION
WHERE KIND LIKE '船舶%'
  AND LENGTH_M >= 200`,part:`WHERE KIND LIKE '船舶%'`}],see:[`compare`,`and_or`,`like`,`in`,`is_null`,`having`]},{id:`group_by`,group:`絞り込み・集計・並べ替え`,name:`GROUP BY`,keys:[`GROUP BY`,`GROUP`],words:`集計 グループ ごとに まとめる 件数`,short:`同じ値の行を 1 つにまとめて集計する`,form:`SELECT まとめる列, COUNT(*)
FROM 表
GROUP BY まとめる列`,body:[`COUNT・SUM・AVG などの集計の関数と組み合わせて使う。`,"`GROUP BY 1` は SELECT の 1 列目の意味。AS で付けた名前でも指定可能。"],examples:[{code:`SELECT KIND, COUNT(*) AS 件数
FROM TBL_OBSERVATION
GROUP BY KIND
ORDER BY 件数 DESC`},{title:`2 つの列でまとめる`,code:`SELECT KIND, ACTIVITY, COUNT(*) AS 件数
FROM TBL_OBSERVATION
GROUP BY 1, 2
ORDER BY 1, 2`}],notes:[`まとめる列にも集計にも入れない列を SELECT に書くと、まとまりの中のどれか 1 行の値になる（Oracle はエラー）。`],see:[`having`,`count`,`sum`,`howto_count`,`howto_month`]},{id:`having`,group:`絞り込み・集計・並べ替え`,name:`HAVING`,keys:[`HAVING`],words:`集計の後の条件 件数で絞る`,short:`まとめた後の値で絞り込む`,form:`GROUP BY 列
HAVING 条件`,examples:[{title:`2 件以上の種別`,code:`SELECT KIND, COUNT(*) AS 件数
FROM TBL_OBSERVATION
GROUP BY KIND
HAVING COUNT(*) >= 2
ORDER BY 件数 DESC`,part:`HAVING COUNT(*) >= 2`}],see:[`group_by`,`where`,`howto_duplicate`]},{id:`order_by`,group:`絞り込み・集計・並べ替え`,name:`ORDER BY`,keys:[`ORDER BY`,`ORDER`,`ASC`,`DESC`,`NULLS`],words:`並べ替え ソート 昇順 降順 大きい順 新しい順`,short:`結果の並び順を決める`,form:`ORDER BY 列 DESC, 列`,args:[[`ASC`,`小さい順・古い順（省略時の既定）`],[`DESC`,`大きい順・新しい順`],[`NULLS LAST`,`空の値を末尾に`]],examples:[{code:`SELECT KIND, LENGTH_M
FROM TBL_OBSERVATION
WHERE KIND LIKE '船舶%'
ORDER BY LENGTH_M DESC NULLS LAST
LIMIT 3`,part:`ORDER BY LENGTH_M DESC NULLS LAST`}],notes:[`ORDER BY がないと並び順は不定。グラフの棒・折れ線の順が重要なときは必ず書く。`,`空の値（NULL）は最も小さい値として並ぶ（Oracle は最も大きい値）。`],see:[`limit`,`howto_top`]},{id:`limit`,group:`絞り込み・集計・並べ替え`,name:`LIMIT・OFFSET`,keys:[`LIMIT`,`OFFSET`],words:`上位 件数を制限 先頭 トップ ROWNUM`,short:`先頭から指定した行数だけ返す`,form:`LIMIT 行数
LIMIT 行数 OFFSET 読み飛ばす行数`,examples:[{title:`長い順の 2〜3 位`,code:`SELECT KIND, LENGTH_M
FROM TBL_OBSERVATION
ORDER BY LENGTH_M DESC
LIMIT 2 OFFSET 1`,part:`LIMIT 10`}],notes:[`ORDER BY と組み合わせて使う。並び順を指定しないと、どの行が残るかは不定。`],oracle:`FETCH FIRST n ROWS ONLY、ROWNUM`,see:[`order_by`,`howto_top`,`ora_rownum`]},{id:`case`,group:`計算と読み替え`,name:`CASE（場合分け）`,keys:[`CASE`,`WHEN`,`THEN`,`ELSE`,`END`],words:`条件分岐 もし 読み替え 区分 IF DECODE`,short:`条件によって返す値を変える`,form:`CASE WHEN 条件 THEN 値
     WHEN 条件 THEN 値
     ELSE 値 END`,body:[`上から順に調べ、最初に合った THEN の値を返す。どれにも合わず ELSE もなければ NULL。`],examples:[{code:`SELECT KIND, LENGTH_M,
       CASE WHEN LENGTH_M >= 200 THEN '大型'
            WHEN LENGTH_M >= 100 THEN '中型'
            WHEN LENGTH_M IS NULL THEN '不明'
            ELSE '小型' END AS 大きさ
FROM TBL_OBSERVATION
LIMIT 5`,part:`CASE WHEN LENGTH_M >= 200 THEN '大型' ELSE '小型' END`}],see:[`iif`,`coalesce`,`howto_pivot`,`ora_decode`]},{id:`cast`,group:`計算と読み替え`,name:`CAST（型の変換）`,keys:[`CAST`],words:`変換 数値にする 文字にする 整数 小数 TO_NUMBER`,short:`値を数や文字に変換する`,form:`CAST(値 AS 型)`,args:[[`INTEGER`,`整数（小数点以下は切り捨て）`],[`REAL`,`小数`],[`TEXT`,`文字`]],examples:[{code:`SELECT CAST('42' AS INTEGER) + 1 AS 整数,
       CAST('12.5' AS REAL) AS 小数,
       CAST(180 AS TEXT) || ' m' AS 文字`,part:`CAST(LENGTH_M AS INTEGER)`}],notes:[`数として解釈不可の文字は 0 になる（エラーにならない）。`],oracle:`TO_NUMBER・TO_CHAR`,see:[`typeof`,`round`,`divide`]},{id:`comment`,group:`計算と読み替え`,name:`コメント`,keys:[`--`],words:`メモ 注釈 無効にする`,short:`-- から行の終わりまでは実行しない`,form:`-- 1 行のメモ
/* 複数行のメモ */`,body:["文の最初の行に `-- 種別ごとの件数` と書くと、「履歴」の題名になる。"],examples:[{code:`-- 停泊の件数
SELECT COUNT(*) AS 件数
FROM TBL_OBSERVATION
WHERE ACTIVITY = '停泊'  -- 航行は除く`}]},{id:`join`,group:`表の結合`,name:`JOIN（結合）`,keys:[`JOIN`,`INNER`,`INNER JOIN`,`ON`,`USING`],words:`結合 つなげる 紐付け 2 つの表 内部結合`,short:`2 つの表を、同じ値の列で結合する`,form:`FROM 表1 AS a
JOIN 表2 AS b ON a.列 = b.列`,body:[`両方の表にある行だけが残る。片方にしかない行も残すには LEFT JOIN を使う。`],examples:[{title:`観測記録に、その画像の評価を付ける`,code:`SELECT o.OBS_ID, o.KIND, r.RATING
FROM TBL_OBSERVATION AS o
JOIN TBL_IMAGE_REVIEW AS r ON r.IMAGE_ID = o.IMAGE_ID
ORDER BY o.OBS_ID`,part:`JOIN TBL_IMAGE_REVIEW AS r ON r.IMAGE_ID = o.IMAGE_ID`}],notes:[`相手に同じ値の行が 2 つあると、行が 2 倍に増える。件数が合わないときは「結合で件数・合計が増える」を参照。`],see:[`left_join`,`howto_missing`,`err_double`,`err_ambiguous`]},{id:`left_join`,group:`表の結合`,name:`LEFT JOIN（左の表をすべて残す）`,keys:[`LEFT JOIN`,`LEFT`,`OUTER`,`RIGHT`,`FULL`],words:`外部結合 残す 欠けた行`,short:`左の表の行をすべて残し、相手がなければ NULL にする`,form:`FROM 表1 AS a
LEFT JOIN 表2 AS b ON a.列 = b.列`,body:[`RIGHT JOIN（右をすべて残す）と FULL JOIN（両方をすべて残す）もある。`],examples:[{code:`SELECT o.OBS_ID, o.IMAGE_ID, r.RATING
FROM TBL_OBSERVATION AS o
LEFT JOIN TBL_IMAGE_REVIEW AS r ON r.IMAGE_ID = o.IMAGE_ID
ORDER BY o.OBS_ID
LIMIT 4`,part:`LEFT JOIN TBL_IMAGE_REVIEW AS r ON r.IMAGE_ID = o.IMAGE_ID`}],notes:[`相手の表の条件は WHERE ではなく ON に書く。WHERE に書くと、相手のない行が除かれて JOIN と同じになる。`],oracle:`同じ書き方。古い (+) の書き方は使用不可`,see:[`join`,`howto_missing`,`ora_plus`]},{id:`cross_join`,group:`表の結合`,name:`CROSS JOIN（総当たり）`,keys:[`CROSS JOIN`,`CROSS`],words:`総当たり 組み合わせ 直積`,short:`2 つの表のすべての組み合わせを作成する`,form:`FROM 表1 CROSS JOIN 表2`,examples:[{code:`WITH 活動(活動) AS (VALUES ('停泊'), ('航行')),
     年(年) AS (VALUES (2025), (2026))
SELECT 年, 活動
FROM 年 CROSS JOIN 活動`}],notes:[`行数は 2 つの表の行数の積になる。大きな表どうしでは使わない。`],see:[`join`,`howto_zero_days`]},{id:`union`,group:`表の結合`,name:`UNION ALL・UNION（縦に結合）`,keys:[`UNION`,`UNION ALL`,`ALL`],words:`縦に結合 足し合わせる 合わせる`,short:`2 つの SELECT の結果を縦に並べる`,form:`SELECT 列 FROM 表1
UNION ALL
SELECT 列 FROM 表2`,args:[[`UNION ALL`,`そのまま並べる（速い）`],[`UNION`,`同じ行を 1 つにまとめる`]],examples:[{code:`SELECT '観測記録' AS 表, COUNT(*) AS 件数 FROM TBL_OBSERVATION
UNION ALL
SELECT '撮像依頼', COUNT(*) FROM TBL_IMAGING_REQUEST`}],notes:[`列の数を同じにする。見出しは 1 つ目の SELECT のものになる。`,`ORDER BY は最後に 1 回だけ書く。`],see:[`except`,`err_union`]},{id:`except`,group:`表の結合`,name:`EXCEPT・INTERSECT（差・共通）`,keys:[`EXCEPT`,`INTERSECT`],words:`差集合 積集合 MINUS 片方だけ 両方にある`,short:`片方だけにある行、両方にある行を求める`,form:`SELECT 列 FROM 表1
EXCEPT
SELECT 列 FROM 表2`,args:[[`EXCEPT`,`1 つ目にあって 2 つ目にない行`],[`INTERSECT`,`両方にある行`]],examples:[{title:`評価のない画像`,code:`SELECT IMAGE_ID FROM TBL_OBSERVATION
EXCEPT
SELECT IMAGE_ID FROM TBL_IMAGE_REVIEW`}],oracle:`EXCEPT は MINUS`,see:[`union`,`howto_missing`,`exists`]},{id:`with`,group:`組み立てる`,name:`WITH（途中の結果に名前を付ける）`,keys:[`WITH`],words:`共通表式 CTE 一時的な表 段階 分けて書く`,short:`途中の SELECT に名前を付け、以降で表として使う`,form:`WITH 名前 AS (SELECT …),
     名前2 AS (SELECT … FROM 名前)
SELECT … FROM 名前2`,body:[`長い文を段階ごとに分けて記述可能。上から順に読めるため、修正しやすい。`],examples:[{title:`種別ごとに数えてから、平均より多いものを求める`,code:`WITH 数 AS (
  SELECT KIND, COUNT(*) AS 件数
  FROM TBL_OBSERVATION
  GROUP BY KIND
)
SELECT KIND, 件数
FROM 数
WHERE 件数 > (SELECT AVG(件数) FROM 数)`}],see:[`recursive`,`subquery`]},{id:`recursive`,group:`組み立てる`,name:`WITH RECURSIVE（繰り返し）`,keys:[`RECURSIVE`,`GENERATE_SERIES`],words:`再帰 連番 カレンダー 階層 木 親子 CONNECT BY`,short:`前の行から次の行を作成する。連番・日付の一覧・親子関係をたどるときに使う`,form:`WITH RECURSIVE 名前(列) AS (
  SELECT 最初の値
  UNION ALL
  SELECT 次の値 FROM 名前 WHERE 続ける条件
)
SELECT 列 FROM 名前`,examples:[{title:`日付の一覧`,code:`WITH RECURSIVE 暦(日) AS (
  SELECT '2026-12-24'
  UNION ALL
  SELECT date(日, '+1 day') FROM 暦 WHERE 日 < '2026-12-26'
)
SELECT 日 FROM 暦`}],notes:[`継続の条件がないと終了しない。「取消」で停止する。`],see:[`howto_zero_days`,`howto_children`,`with`]},{id:`subquery`,group:`組み立てる`,name:`副問い合わせ（括弧の中の SELECT）`,words:`サブクエリ 入れ子 中の SELECT`,short:`SELECT の結果を、値・並び・表として使う`,form:`列 = (SELECT MAX(列) FROM 表)
列 IN (SELECT 列 FROM 表)
FROM (SELECT …) AS 別名`,examples:[{title:`最も長いもの`,code:`SELECT OBS_ID, KIND, LENGTH_M
FROM TBL_OBSERVATION
WHERE LENGTH_M = (SELECT MAX(LENGTH_M) FROM TBL_OBSERVATION)`}],see:[`with`,`exists`,`in`]},{id:`exists`,group:`組み立てる`,name:`EXISTS（合う行があるか）`,keys:[`EXISTS`],words:`存在する 存在しない NOT EXISTS ある ない`,short:`内側の SELECT に合う行があれば真`,form:`WHERE EXISTS (SELECT 1 FROM 表2 WHERE 表2.列 = 表1.列)`,examples:[{title:`タンカーが写った画像の評価`,code:`SELECT r.IMAGE_ID, r.RATING
FROM TBL_IMAGE_REVIEW AS r
WHERE EXISTS (SELECT 1 FROM TBL_OBSERVATION AS o
              WHERE o.IMAGE_ID = r.IMAGE_ID
                AND o.KIND = '船舶 > タンカー')`}],see:[`howto_missing`,`in`]},{id:`values`,group:`組み立てる`,name:`VALUES（その場で作る表）`,keys:[`VALUES`],words:`手で書いた表 対応表 一覧を書く`,short:`値を並べて小さな表を作成する`,form:`WITH 名前(列1, 列2) AS (VALUES (値, 値), (値, 値))`,examples:[{title:`読み替えの表を作成して結合する`,code:`WITH 名(活動, 英語) AS (VALUES ('停泊', 'moored'), ('航行', 'underway'))
SELECT o.OBS_ID, 名.英語
FROM TBL_OBSERVATION AS o
JOIN 名 ON 名.活動 = o.ACTIVITY
LIMIT 3`}],see:[`with`,`case`]}],D=(e,t)=>t.map(t=>({...t,chapter:e})),O=[...D(`start`,T),...D(`howto`,y),...D(`statement`,E),...D(`condition`,p),...D(`function`,_),...D(`mikage`,S),...D(`board`,f),...D(`oracle`,w),...D(`error`,h)];export{d as n,O as t};