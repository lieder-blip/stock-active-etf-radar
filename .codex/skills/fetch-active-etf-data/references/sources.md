# Official source map

## Configured ETFs

| ETF | Provider | Config ID | Official page |
| --- | --- | --- | --- |
| 00981A | `ezmoney` | `fund_code=49YTW` | `https://www.ezmoney.com.tw/ETF/Transaction/` |
| 00982A | `capital` | `fund_id=399` | `https://www.capitalfund.com.tw/etf/product/detail/399/buyback` |
| 00984A | `allianz` | `fund_no=E0001` | `https://etf.allianzgi.com.tw/list-trade` |
| 00993A | `allianz` | `fund_no=E0002` | `https://etf.allianzgi.com.tw/list-trade` |

## Date mappings

| Provider | `source_date` | `pcf_date` |
| --- | --- | --- |
| ezmoney | stock row `TranDate` | `PostDate` |
| capital | `data.pcf.date2` | `data.pcf.date1` |
| allianz | `Entries.CNavDt` | `Entries.CPcfdate` |

Never compare holdings using the next-day PCF label when the response exposes the underlying NAV/portfolio date.

## Response notes

### Capital

POST `https://www.capitalfund.com.tw/CFWeb/api/etf/buyback` with `fundId` and `date` (`YYYY/MM/DD`). Stocks are in `data.stocks`; precise weight is `weight`, not `weightRound`.

Historical checks on 2026-08-20 found successful 00982A data back to at least PCF 2025-05-22. Missing weekends and pre-inception dates return code 400 with `沒有查詢到該條件的數據`; classify that requested date as permanently unavailable.

### Allianz

GET `/webapi/api/AntiForgery/GetAntiForgeryToken` with a cookie-aware client. POST `/webapi/api/Fund/GetFundTradeInfo` with the returned token in `X-XSRF-TOKEN`. Select the `DynamicTableData` entry whose `TableTitle` starts with `股票`; ignore futures tables. Published row weights currently have two decimal places.

Missing weekend and pre-inception dates return `查無申購買回清單資料!`; classify that requested date as permanently unavailable. Network or token failures remain retryable.

### Ezmoney

POST `/ETF/Transaction/GetPCF` with `fundCode`, ROC-format date, and `specificDate=true`. Select `asset` where `AssetCode == ST`; holdings are in `Details`. The public hostname may return a self-redirect/WAF response to non-browser clients. Report that failure without using an origin IP, disabling TLS, or otherwise bypassing the control.

TWSE rules place daily active-ETF portfolio disclosure on the issuer's company website. A review in August 2026 found public TWSE product-information pages and an ETF creation/redemption operations platform, but no verified anonymous centralized holdings API suitable for replacing Ezmoney. Do not treat authenticated operations-platform functions as public endpoints. Until the issuer provides an allowed API/download flow, keep the failure retryable and use `ingest-snapshot` for an independently obtained official CSV.

## Sector enrichment

- Listed: `https://isin.twse.com.tw/isin/C_public.jsp?strMode=2`
- OTC: `https://isin.twse.com.tw/isin/C_public.jsp?strMode=4`

Responses are currently MS950 HTML. The columns are security code/name, ISIN, listing date, market, sector, CFI code, and notes. Despite older descriptions using `@`, live rows currently separate the code and name with a full-width space; accept both forms. Cache the combined map for seven days and never make sector refresh failure fatal to ETF collection.
