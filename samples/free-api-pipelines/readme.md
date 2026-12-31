# Sample pipelines

Eighteen pipelines that read free public APIs and small local files. Use them to learn a step
or as a start for your own pipeline. You do not need an account for any of the APIs.

Most of them write to SQL Server. Without one, the steps before the destination still run and
you can look at their rows.

## Try one

1. In the editor, choose **Import pipeline** and pick a file from [`pipelines/`](pipelines/).
2. Flow also creates the API connection that the pipeline needs.
3. Choose your own database in the destination step.
4. Click **Run**.

Start with `01-jsonplaceholder-posts.json`. It is the smallest.

## All samples

| # | Reads | Shows how to |
|---|---|---|
| 01 | JSONPlaceholder posts | Read an API and rename columns |
| 02 | JSONPlaceholder users | Turn nested data into columns |
| 03 | Open-Meteo weather | Check quality, and load again without duplicates |
| 04 | CoinGecko prices | Sort, rank and compare with the row before |
| 05 | GitHub issues | Read page by page and filter with rules |
| 06 | REST Countries | Use SQL for deeply nested data |
| 07 | A public Google Sheet | Read a sheet without a key. The file is named `07-open-library-search.json`. |
| 08 | Frankfurter exchange rates | Turn columns into rows and write to two places |
| 09 | NASA picture of the day | Write to a table and an Excel file |
| 10 | USGS earthquakes | Count and sum by day |
| 11 | CoinGecko and Frankfurter | Join two APIs |
| 12 | REST Countries | Profile every column |
| 13 | `orders.csv` | Use one result in two branches |
| 14 | `orders.csv`, a customer table and REST Countries | Look up values and keep the history of changes |
| 15 | `daily_sales.csv` | Pivot, unpivot and make an Excel report |
| 16 | `signups.csv` | Check rows and send them to different places |
| 17 | GitHub issues | Send alerts to Slack, email and a webhook |
| 18 | `products.xml` | Wait for a file, loop over rows and move the file away |

Sample 17 has placeholder addresses for Slack, email and the webhook. Replace them before you
expect a message.

## Import all of them

With Flow running and a SQL Server connection saved:

```powershell
cd samples\free-api-pipelines
.\import.ps1 -ConnectionName "my_sql_server"
```

The script puts your connection into each pipeline and saves all 18 as drafts. Add
`-BaseUrl http://localhost:8001` if Flow runs at a different address.

Sample 13 has its own connection setting that the script does not change. Choose your
connection in its destination step.

## The local files

The files are in [`data/`](data/). The names and numbers in them are made up. To create them
again, run `python data/generate_sample_data.py`.

If you installed Flow with `pip` or Docker, it does not have this folder. Copy `data/` to
`samples/free-api-pipelines/data/` inside Flow's data folder, or change the file path in the
source step.

- **Sample 14** needs `customers.csv` loaded into `dbo.customers` first.
- **Sample 18** moves `products.xml` to an archive folder at the end. Run the script above to
  get it back.

## If an API says "too many requests"

Free APIs have limits. CoinGecko and the NASA demo key allow only a few requests each hour or
minute. Wait and try again, or use your own key.
