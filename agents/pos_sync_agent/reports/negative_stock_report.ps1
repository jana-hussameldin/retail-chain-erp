# Negative stock report -- reads the restored True5 copy (SELECT only) and writes, on the Desktop:
#   negative_stock_<date>.pdf   summary + the 40 largest per branch, for printing
#   negative_stock_<date>.csv   every negative item, for the warehouse in Excel
# Nothing leaves this machine.

$ErrorActionPreference = 'Stop'
$server   = 'localhost\SQLEXPRESS'
$database = 'true5'
$topPerStore = 40

$cn = New-Object System.Data.SqlClient.SqlConnection "Server=$server;Integrated Security=True;Database=$database"
$cn.Open()
function Q($sql) {
    $c = $cn.CreateCommand(); $c.CommandText = $sql; $c.CommandTimeout = 0
    $t = New-Object System.Data.DataTable; $t.Load($c.ExecuteReader()); ,$t
}

$months = (Q "SELECT name FROM sys.tables WHERE name LIKE 'STO_TRANS_HEADER[_][0-9][0-9][_][0-9][0-9]' ORDER BY name").Rows |
          ForEach-Object { $_.name.Substring(17) }
$h = ($months | ForEach-Object { "SELECT '$_' AS m, STH_ID, SSTT_ID, STH_STATUS, STO_ID, STH_DOC_DATE FROM STO_TRANS_HEADER_$_" }) -join ' UNION ALL '
$l = ($months | ForEach-Object { "SELECT '$_' AS m, STH_ID, ITEM_ID, STL_TO_STO, STL_QTY FROM STO_TRANS_LINES_$_" }) -join ' UNION ALL '

Write-Host 'Reading True5 ...' -ForegroundColor Cyan
$rows = (Q @"
WITH h AS ($h), l AS ($l),
mv AS (SELECT h.STO_ID, h.SSTT_ID, h.STH_STATUS, h.STH_DOC_DATE AS d, l.ITEM_ID, l.STL_TO_STO, l.STL_QTY AS q
       FROM l JOIN h ON h.m = l.m AND h.STH_ID = l.STH_ID),
lastday AS (SELECT MAX(d) AS d FROM mv WHERE SSTT_ID = 51),
inb  AS (SELECT STO_ID, ITEM_ID, MIN(d) AS first_in, MAX(d) AS last_in FROM mv
         WHERE SSTT_ID IN (1, 2, 9, 22, 100) AND ISNULL(STH_STATUS, 1) <> 99 GROUP BY STO_ID, ITEM_ID),
sal  AS (SELECT mv.STO_ID, mv.ITEM_ID, MIN(mv.d) AS first_sale,
                SUM(CASE WHEN mv.d >= DATEADD(day, -30, ld.d) THEN mv.q ELSE 0 END) AS sold_30
         FROM mv CROSS JOIN lastday ld WHERE mv.SSTT_ID = 51 GROUP BY mv.STO_ID, mv.ITEM_ID),
pend AS (SELECT STL_TO_STO AS STO_ID, ITEM_ID, SUM(q) AS pend_qty FROM mv
         -- 99 on a transfer-out means it was received (911 such docs, 916 transfer-ins); still open = anything else
         WHERE SSTT_ID = 15 AND ISNULL(STH_STATUS, 1) <> 99 AND STL_TO_STO IS NOT NULL GROUP BY STL_TO_STO, ITEM_ID),
nm   AS (SELECT ITEM_ID, LTRIM(RTRIM(CAST(ITEM_NAME1 AS nvarchar(100)))) AS name FROM ITEMS),
twin AS (SELECT DISTINCT c.STO_ID, n1.ITEM_ID FROM COM_STO_ITEMS c
         JOIN nm n2 ON n2.ITEM_ID = c.ITEM_ID
         JOIN nm n1 ON n1.name = n2.name AND n1.ITEM_ID <> n2.ITEM_ID AND n1.name <> ''
         WHERE c.CSI_CURRENT_BALANCE > 0),
code AS (SELECT ITEM_ID, MIN(CAST(IC_CODE AS nvarchar(40))) AS code FROM ITEM_CODES GROUP BY ITEM_ID)
SELECT s.STO_ID, CAST(s.STO_NAME1 AS nvarchar(60)) AS store, cd.code, nm.name,
       CAST(u.UNIT_NAME1 AS nvarchar(30)) AS unit,
       c.CSI_CURRENT_BALANCE AS balance,
       COALESCE(NULLIF(c.csi_avr_cost, 0), NULLIF(c.CSI_LAST_PUR_PRICE, 0)) AS unit_cost,
       -c.CSI_CURRENT_BALANCE * COALESCE(NULLIF(c.csi_avr_cost, 0), NULLIF(c.CSI_LAST_PUR_PRICE, 0)) AS value,
       i.last_in, sa.first_sale, ISNULL(sa.sold_30, 0) AS sold_30, ISNULL(p.pend_qty, 0) AS pending_in,
       CASE WHEN p.pend_qty > 0 THEN 1
            WHEN t.ITEM_ID IS NOT NULL THEN 2
            WHEN i.first_in IS NULL AND ISNULL(c.CSI_START_BALANCE, 0) <= 0 THEN 3
            WHEN sa.first_sale < i.first_in THEN 4
            ELSE 5 END AS cause
FROM COM_STO_ITEMS c
JOIN STORES s ON s.STO_ID = c.STO_ID
LEFT JOIN nm ON nm.ITEM_ID = c.ITEM_ID
LEFT JOIN code cd ON cd.ITEM_ID = c.ITEM_ID
LEFT JOIN COM_ITEMS ci ON ci.ITEM_ID = c.ITEM_ID AND ci.COM_ID = c.COM_ID
LEFT JOIN UNITS u ON u.UNIT_ID = ci.CI_STORE_UNIT
LEFT JOIN inb i  ON i.STO_ID = c.STO_ID AND i.ITEM_ID = c.ITEM_ID
LEFT JOIN sal sa ON sa.STO_ID = c.STO_ID AND sa.ITEM_ID = c.ITEM_ID
LEFT JOIN pend p ON p.STO_ID = c.STO_ID AND p.ITEM_ID = c.ITEM_ID
LEFT JOIN twin t ON t.STO_ID = c.STO_ID AND t.ITEM_ID = c.ITEM_ID
WHERE c.CSI_CURRENT_BALANCE < 0
ORDER BY s.STO_ID, value DESC
"@).Rows
$asOf = (Q "SELECT MAX(STH_DOC_DATE) AS d FROM STO_TRANS_HEADER_$($months[-1]) WHERE SSTT_ID = 51").Rows[0].d
$cn.Close()
Write-Host ("{0} negative items" -f $rows.Count) -ForegroundColor Green

$causes = [ordered]@{
  '1' = @('تحويل لسه ماتستلمش', 'فيه إذن تحويل للفرع ده بالصنف ده لسه مفتوح (ماتقفلش بإذن إضافة)', 'الفرع يأكد استلام التحويل في True5')
  '2' = @('نفس الصنف بكود تاني', 'صنف بنفس الاسم في نفس الفرع رصيده زيادة', 'توحيد الكود مع تروتيك، وتسوية الرصيدين')
  '3' = @('مفيش استلام مسجّل', 'لا شراء ولا تحويل ولا إضافة للصنف في الفرع ده من مايو', 'مراجعة فواتير الشراء اللي ماتدخلتش')
  '4' = @('اتباع قبل ما يتسجّل استلامه', 'أول بيع قبل أول استلام', 'تسجيل الاستلام وقت وصول البضاعة')
  '5' = @('اتباع أكتر من المستلم', 'فيه استلام، بس المبيعات أكتر منه', 'جرد للصنف ومطابقته')
}
function E($v) { [System.Net.WebUtility]::HtmlEncode([string]$v) }
function N0($v) { if ($v -is [DBNull] -or $null -eq $v) { '—' } else { '{0:N0}' -f [decimal]$v } }
function N2($v) { if ($v -is [DBNull] -or $null -eq $v) { '—' } else { ([decimal]$v).ToString('0.##') } }
function D($v)  { if ($v -is [DBNull] -or $null -eq $v) { '—' } else { ([datetime]$v).ToString('yyyy-MM-dd') } }

$stores = $rows | Group-Object STO_ID | Sort-Object { [int]$_.Name }
$sb = New-Object System.Text.StringBuilder
[void]$sb.Append(@"
<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>الأرصدة السالبة</title><style>
@page { size: A4 landscape; margin: 10mm; }
body { font-family: 'Segoe UI', Tahoma, sans-serif; font-size: 9pt; color: #1d2433; margin: 0; }
h1 { font-size: 16pt; margin: 0 0 2px; } h2 { font-size: 12pt; color: #1f4e8c; margin: 14px 0 4px; break-after: avoid; }
.sub { color: #5d6677; margin-bottom: 8px; }
table { width: 100%; border-collapse: collapse; margin-bottom: 6px; }
th, td { border: 1px solid #d4d9e2; padding: 2px 6px; text-align: right; }
th { background: #eef2f8; } tr { break-inside: avoid; }
td.n { text-align: left; direction: ltr; } .tot td { font-weight: bold; background: #f6f7fa; }
.c1 { background: #e8eef8; } .c2 { background: #f3e8f8; } .c3 { background: #fbe7e7; } .c4 { background: #fdf1dc; } .c5 { background: #eef2f3; }
.store { break-before: page; } .note { color: #5d6677; font-size: 8.5pt; }
</style></head><body>
<h1>الأصناف اللي رصيدها بالسالب في كل فرع</h1>
<div class="sub">من نسخة True5 · آخر بيع في البيانات: $(D $asOf) · $($rows.Count) صنف · القيمة = الكمية × متوسط التكلفة (أو آخر سعر شراء)</div>
<div class="note">«السبب المحتمل» مستنتج من حركة الصنف في True5 علشان يوجّه المراجعة، وليس حكمًا نهائيًا.</div>
<h2>الأسباب وإزاي تتصلّح</h2>
<table><tr><th>#</th><th>السبب المحتمل</th><th>إزاي عرفناه</th><th>الإجراء</th></tr>
"@)
foreach ($k in $causes.Keys) { [void]$sb.Append("<tr class='c$k'><td>$k</td><td>$($causes["$k"][0])</td><td>$($causes["$k"][1])</td><td>$($causes["$k"][2])</td></tr>") }
[void]$sb.Append('</table><h2>ملخص الفروع</h2><table><tr><th>الفرع</th><th>أصناف بالسالب</th><th>القيمة</th><th>بدون تكلفة</th>')
foreach ($k in $causes.Keys) { [void]$sb.Append("<th class='c$k'>$k</th>") }
[void]$sb.Append('</tr>')
$totCount = 0; $totValue = [decimal]0
foreach ($g in $stores) {
    $val = ($g.Group | Where-Object { $_.value -isnot [DBNull] } | Measure-Object value -Sum).Sum
    $noCost = ($g.Group | Where-Object { $_.value -is [DBNull] }).Count
    $totCount += $g.Count; $totValue += [decimal]$val
    [void]$sb.Append("<tr><td>$(E $g.Group[0].store)</td><td class='n'>$($g.Count)</td><td class='n'>$(N0 $val)</td><td class='n'>$noCost</td>")
    foreach ($k in $causes.Keys) { [void]$sb.Append("<td class='n c$k'>$(($g.Group | Where-Object { $_.cause -eq $k }).Count)</td>") }
    [void]$sb.Append('</tr>')
}
[void]$sb.Append("<tr class='tot'><td>الإجمالي</td><td class='n'>$totCount</td><td class='n'>$(N0 $totValue)</td><td></td>")
foreach ($k in $causes.Keys) { [void]$sb.Append("<td class='n'>$(($rows | Where-Object { $_.cause -eq $k }).Count)</td>") }
[void]$sb.Append('</tr></table>')

foreach ($g in $stores) {
    [void]$sb.Append("<div class='store'><h2>$(E $g.Group[0].store) — أكبر $topPerStore صنف بالقيمة (من $($g.Count))</h2>")
    [void]$sb.Append('<table><tr><th>الكود</th><th>الصنف</th><th>الوحدة</th><th>الرصيد</th><th>القيمة</th><th>بيع آخر 30 يوم</th><th>تحويل معلّق</th><th>آخر استلام</th><th>السبب المحتمل</th></tr>')
    foreach ($r in ($g.Group | Select-Object -First $topPerStore)) {
        $k = [int]$r.cause
        [void]$sb.Append("<tr><td class='n'>$(E $r.code)</td><td>$(E $r.name)</td><td>$(E $r.unit)</td><td class='n'>$(N2 $r.balance)</td><td class='n'>$(N0 $r.value)</td><td class='n'>$(N2 $r.sold_30)</td><td class='n'>$(N2 $r.pending_in)</td><td class='n'>$(D $r.last_in)</td><td class='c$k'>$k · $($causes["$k"][0])</td></tr>")
    }
    [void]$sb.Append('</table></div>')
}
[void]$sb.Append('</body></html>')

$desk = [Environment]::GetFolderPath('Desktop')
$stamp = Get-Date -Format 'yyyyMMdd'
$html = Join-Path $desk "negative_stock_$stamp.html"
$pdf  = Join-Path $desk "negative_stock_$stamp.pdf"
$csv  = Join-Path $desk "negative_stock_$stamp.csv"
[IO.File]::WriteAllText($html, $sb.ToString(), [Text.Encoding]::UTF8)

$rows | ForEach-Object {
    [pscustomobject]@{ store = $_.store; code = $_.code; item = $_.name; unit = $_.unit
        balance = $_.balance; unit_cost = $_.unit_cost; value = $_.value; sold_last_30_days = $_.sold_30
        pending_transfer_in = $_.pending_in; last_receipt = (D $_.last_in); first_sale = (D $_.first_sale)
        cause = "$($_.cause) - $($causes[[string]$_.cause][0])" }
} | Export-Csv $csv -NoTypeInformation -Encoding UTF8

$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
          "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($edge) {
    Start-Process -FilePath $edge -Wait -ArgumentList @('--headless=new', '--disable-gpu', '--no-pdf-header-footer',
        "--print-to-pdf=`"$pdf`"", "`"$(([Uri]$html).AbsoluteUri)`"")
}
if (Test-Path $pdf) { Write-Host "Saved: $pdf" -ForegroundColor Green; Start-Process $pdf }
else { Write-Host "PDF not created - opening the HTML; print it with Ctrl+P > Save as PDF." -ForegroundColor Yellow; Start-Process $html }
Write-Host "Saved: $csv" -ForegroundColor Green
