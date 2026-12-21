import urllib.parse

import pytest
from bs4 import BeautifulSoup as Soup

from datasette.app import Datasette
from datasette.utils.asgi import Response

EXPECTED_TABLE_CSV = """id,content
1,hello
2,world
3,
4,RENDER_CELL_DEMO
5,RENDER_CELL_ASYNC
""".replace("\n", "\r\n")

EXPECTED_CUSTOM_CSV = """content
hello
world
""".replace("\n", "\r\n")

EXPECTED_TABLE_WITH_LABELS_CSV = """
pk,created,planet_int,on_earth,state,_city_id,_city_id_label,_neighborhood,tags,complex_array,distinct_some_null,n
1,2019-01-14 08:00:00,1,1,CA,1,San Francisco,Mission,"[""tag1"", ""tag2""]","[{""foo"": ""bar""}]",one,n1
2,2019-01-14 08:00:00,1,1,CA,1,San Francisco,Dogpatch,"[""tag1"", ""tag3""]",[],two,n2
3,2019-01-14 08:00:00,1,1,CA,1,San Francisco,SOMA,[],[],,
4,2019-01-14 08:00:00,1,1,CA,1,San Francisco,Tenderloin,[],[],,
5,2019-01-15 08:00:00,1,1,CA,1,San Francisco,Bernal Heights,[],[],,
6,2019-01-15 08:00:00,1,1,CA,1,San Francisco,Hayes Valley,[],[],,
7,2019-01-15 08:00:00,1,1,CA,2,Los Angeles,Hollywood,[],[],,
8,2019-01-15 08:00:00,1,1,CA,2,Los Angeles,Downtown,[],[],,
9,2019-01-16 08:00:00,1,1,CA,2,Los Angeles,Los Feliz,[],[],,
10,2019-01-16 08:00:00,1,1,CA,2,Los Angeles,Koreatown,[],[],,
11,2019-01-16 08:00:00,1,1,MI,3,Detroit,Downtown,[],[],,
12,2019-01-17 08:00:00,1,1,MI,3,Detroit,Greektown,[],[],,
13,2019-01-17 08:00:00,1,1,MI,3,Detroit,Corktown,[],[],,
14,2019-01-17 08:00:00,1,1,MI,3,Detroit,Mexicantown,[],[],,
15,2019-01-17 08:00:00,2,0,MC,4,Memnonia,Arcadia Planitia,[],[],,
""".lstrip().replace("\n", "\r\n")

EXPECTED_TABLE_WITH_NULLABLE_LABELS_CSV = """
pk,foreign_key_with_label,foreign_key_with_label_label,foreign_key_with_blank_label,foreign_key_with_blank_label_label,foreign_key_with_no_label,foreign_key_with_no_label_label,foreign_key_compound_pk1,foreign_key_compound_pk2
1,1,hello,3,,1,1,a,b
2,,,,,,,,
""".lstrip().replace("\n", "\r\n")


async def test_table_csv(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key.csv?_oh=1")
    assert response.status_code == 200
    assert not response.headers.get("Access-Control-Allow-Origin")
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == EXPECTED_TABLE_CSV


async def test_table_csv_cors_headers(ds_client_with_cors):
    response = await ds_client_with_cors.get("/fixtures/simple_primary_key.csv")
    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == "*"


async def test_table_csv_no_header(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key.csv?_header=off")
    assert response.status_code == 200
    assert not response.headers.get("Access-Control-Allow-Origin")
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == EXPECTED_TABLE_CSV.split("\r\n", 1)[1]


async def test_table_csv_with_labels(ds_client):
    response = await ds_client.get("/fixtures/facetable.csv?_labels=1")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == EXPECTED_TABLE_WITH_LABELS_CSV


async def test_table_csv_with_nullable_labels(ds_client):
    response = await ds_client.get("/fixtures/foreign_key_references.csv?_labels=1")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == EXPECTED_TABLE_WITH_NULLABLE_LABELS_CSV


async def test_table_csv_with_invalid_labels():
    # https://github.com/simonw/datasette/issues/2214
    ds = Datasette(
        config={
            "databases": {
                "db_2214": {
                    "tables": {
                        "t2": {
                            "label_column": "name",
                        }
                    }
                }
            }
        }
    )
    await ds.invoke_startup()
    db = ds.add_memory_database("db_2214")
    await db.execute_write_script("""
        create table t1 (id integer primary key, name text);
        insert into t1 (id, name) values (1, 'one');
        insert into t1 (id, name) values (2, 'two');
        create table t2 (textid text primary key, name text);
        insert into t2 (textid, name) values ('a', 'alpha');
        insert into t2 (textid, name) values ('b', 'beta');
        create table if not exists maintable (
            id integer primary key,
            fk_integer integer references t1(id),
            fk_text text references t2(textid)
        );
        insert into maintable (id, fk_integer, fk_text) values (1, 1, 'a');
        insert into maintable (id, fk_integer, fk_text) values (2, 3, 'b'); -- invalid fk_integer
        insert into maintable (id, fk_integer, fk_text) values (3, 2, 'c'); -- invalid fk_text
    """)
    response = await ds.client.get("/db_2214/maintable.csv?_labels=1")
    assert response.status_code == 200
    assert response.text == (
        "id,fk_integer,fk_integer_label,fk_text,fk_text_label\r\n"
        "1,1,one,a,alpha\r\n"
        "2,3,,b,beta\r\n"
        "3,2,two,c,\r\n"
    )


async def test_table_csv_blob_columns(ds_client):
    response = await ds_client.get("/fixtures/binary_data.csv")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == (
        "rowid,data\r\n"
        "1,http://localhost/fixtures/binary_data/1.blob?_blob_column=data\r\n"
        "2,http://localhost/fixtures/binary_data/2.blob?_blob_column=data\r\n"
        "3,\r\n"
    )


async def test_view_csv_blob_columns(ds_client):
    # https://github.com/simonw/datasette/issues/2601
    response = await ds_client.get("/fixtures/binary_data_view.csv")
    assert response.status_code == 200
    assert response.text == (
        "data\r\n"
        "http://localhost/fixtures/binary_data_view.blob?_blob_column=data&_blob_hash=f3088978da8f9aea479ffc7f631370b968d2e855eeb172bea7f6c7a04262bb6d\r\n"
        "http://localhost/fixtures/binary_data_view.blob?_blob_column=data&_blob_hash=b835b0483cedb86130b9a2c280880bf5fadc5318ddf8c18d0df5204d40df1724\r\n"
        '""\r\n'
    )


@pytest.mark.parametrize("extension", ["csv", "tsv"])
async def test_streamed_view_blob_downloads(ds_client, extension):
    response = await ds_client.get(
        f"/fixtures/binary_data_view.{extension}?_stream=1&_size=1&_sort_desc=data"
    )
    assert response.status_code == 200
    links = response.text.splitlines()[1:3]
    assert len(links) == 2
    for link, expected in zip(
        links, (b"\x15\x1c\x03\xc7\xad\x05\xfe", b"\x15\x1c\x02\xc7\xad\x05\xfe")
    ):
        download = await ds_client.get(link.removeprefix("http://localhost"))
        assert download.status_code == 200
        assert download.content == expected


async def test_streamed_view_blob_downloads_with_sort_ties():
    # A smaller LIMIT can change which index SQLite uses, reordering ties.
    ds = Datasette(memory=True, settings={"default_page_size": 5})
    try:
        db = ds.add_memory_database("data")
        await db.execute_write_script("""
            create table items(x integer, y integer, data blob);
            create index items_x on items(x);
            create index items_y on items(y);
            with recursive nums(n) as (select 1 union all select n+1 from nums where n<20)
            insert into items select 1, 21-n, cast(n as blob) from nums;
            create view files as select * from items;
        """)
        response = await ds.client.get("/data/files.csv?_stream=1&y__lt=20&_sort=x")
        rows = response.text.splitlines()[1:]
        assert len(rows) == 19
        for row in rows:
            _, y, url = row.split(",")
            download = await ds.client.get(url.removeprefix("http://localhost"))
            assert download.status_code == 200
            assert download.content == str(21 - int(y)).encode()
    finally:
        ds.close()


async def test_custom_sql_csv_blob_columns(ds_client):
    response = await ds_client.get(
        "/fixtures/-/query.csv?sql=select+rowid,+data+from+binary_data"
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == (
        "rowid,data\r\n"
        '1,"http://localhost/fixtures/-/query.blob?sql=select+rowid,+data+from+binary_data&_blob_column=data&_blob_hash=f3088978da8f9aea479ffc7f631370b968d2e855eeb172bea7f6c7a04262bb6d"\r\n'
        '2,"http://localhost/fixtures/-/query.blob?sql=select+rowid,+data+from+binary_data&_blob_column=data&_blob_hash=b835b0483cedb86130b9a2c280880bf5fadc5318ddf8c18d0df5204d40df1724"\r\n'
        "3,\r\n"
    )


async def test_custom_sql_csv(ds_client):
    response = await ds_client.get(
        "/fixtures/-/query.csv?sql=select+content+from+simple_primary_key+limit+2"
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == EXPECTED_CUSTOM_CSV


# 150 rows, more than the max_returned_rows of 100 used by the fixtures
TOO_MANY_ROWS_SQL = (
    "with recursive c(x) as (select 1 union all select x + 1 from c limit 150) "
    "select x from c"
)


@pytest.mark.parametrize("extension", ("csv", "tsv", "json"))
async def test_custom_sql_truncated_headers(ds_client, extension):
    # https://github.com/simonw/datasette/issues/1553
    response = await ds_client.get(
        f"/fixtures/-/query.{extension}?"
        + urllib.parse.urlencode({"sql": TOO_MANY_ROWS_SQL})
    )
    assert response.status_code == 200
    assert response.headers["Datasette-Truncated"] == "true"
    assert response.headers["Datasette-Max-Returned-Rows"] == "100"
    if extension == "json":
        assert response.json()["truncated"] is True
    else:
        # Header row plus the 100 rows that were returned
        assert len(response.text.splitlines()) == 101


@pytest.mark.parametrize(
    "path",
    (
        "/fixtures/-/query.csv?sql=select+content+from+simple_primary_key",
        "/fixtures/-/query.json?sql=select+content+from+simple_primary_key",
        # Stored queries send the header too
        "/fixtures/pragma_cache_size.csv",
    ),
)
async def test_custom_sql_not_truncated_headers(ds_client, path):
    response = await ds_client.get(path)
    assert response.status_code == 200
    assert response.headers["Datasette-Truncated"] == "false"
    assert "Datasette-Max-Returned-Rows" not in response.headers


FOUR_ROWS_SQL = "select 1 as n union all select 2 union all select 3 union all select 4"


@pytest.mark.parametrize("extension", ("csv", "json"))
async def test_custom_sql_truncated_when_limit_matches_page_size(extension):
    # A query used to return one row more than max_returned_rows when that
    # was the same as default_page_size. Idea from PR #2963 by kokokoXUY.
    ds = Datasette(
        memory=True, settings={"max_returned_rows": 2, "default_page_size": 2}
    )
    try:
        response = await ds.client.get(
            f"/_memory/-/query.{extension}?"
            + urllib.parse.urlencode({"sql": FOUR_ROWS_SQL})
        )
        assert response.status_code == 200
        assert response.headers["Datasette-Truncated"] == "true"
        assert response.headers["Datasette-Max-Returned-Rows"] == "2"
        if extension == "csv":
            assert response.text == "n\r\n1\r\n2\r\n"
        else:
            assert response.json()["rows"] == [{"n": 1}, {"n": 2}]
        # Tables still paginate in pages of default_page_size
        db = ds.add_memory_database("limit_matches_page_size")
        await db.execute_write(
            "create table t as select value as id from json_each('[1, 2, 3, 4, 5]')"
        )
        page = (await ds.client.get("/limit_matches_page_size/t.json")).json()
        assert [row["id"] for row in page["rows"]] == [1, 2]
        assert page["next"]
    finally:
        ds.close()


async def test_custom_sql_without_row_limit():
    ds = Datasette(memory=True, settings={"max_returned_rows": 0})
    try:
        response = await ds.client.get(
            "/_memory/-/query.csv?" + urllib.parse.urlencode({"sql": FOUR_ROWS_SQL})
        )
        assert response.status_code == 200
        assert response.text == "n\r\n1\r\n2\r\n3\r\n4\r\n"
        assert response.headers["Datasette-Truncated"] == "false"
        assert "Datasette-Max-Returned-Rows" not in response.headers
    finally:
        ds.close()


async def test_custom_sql_truncated_headers_exposed_to_cors(ds_client_with_cors):
    response = await ds_client_with_cors.get(
        "/fixtures/-/query.csv?" + urllib.parse.urlencode({"sql": TOO_MANY_ROWS_SQL})
    )
    assert response.headers["Datasette-Truncated"] == "true"
    assert response.headers["Access-Control-Expose-Headers"] == (
        "Link, Datasette-Truncated, Datasette-Max-Returned-Rows"
    )


@pytest.mark.parametrize(
    "path",
    (
        # Tables paginate using _next= instead, and HTML shows a warning
        "/fixtures/simple_primary_key.csv",
        "/fixtures/simple_primary_key/1.json",
        "/fixtures/-/query?" + urllib.parse.urlencode({"sql": TOO_MANY_ROWS_SQL}),
    ),
)
async def test_truncated_headers_only_for_query_exports(ds_client, path):
    response = await ds_client.get(path)
    assert response.status_code == 200
    assert "Datasette-Truncated" not in response.headers
    assert "Datasette-Max-Returned-Rows" not in response.headers


@pytest.mark.parametrize("download", (False, True))
@pytest.mark.parametrize(
    "query_string,expected_error",
    (
        ("sql=select+blah", "no such column: blah"),
        ("sql=select+*+from+missing", "no such table: missing"),
        ("sql=select+from", 'near "from": syntax error'),
        (
            "sql=delete+from+simple_primary_key",
            "Statement must be a SELECT",
        ),
        ("", "?sql= is required"),
        (
            "sql=select+sleep(0.01)&_timelimit=5",
            (
                "SQL query took too long. The time limit is"
                " controlled by the sql_time_limit_ms setting."
            ),
        ),
    ),
)
async def test_custom_sql_csv_errors(ds_client, query_string, expected_error, download):
    if download:
        query_string += "&_dl=1"
    response = await ds_client.get(f"/fixtures/-/query.csv?{query_string}")
    assert response.status_code == 400
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert "content-disposition" not in response.headers
    assert response.text == expected_error


async def test_custom_sql_csv_error_head(ds_client):
    response = await ds_client.head("/fixtures/-/query.csv?sql=select+blah")
    assert response.status_code == 400
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.content == b""


async def test_custom_sql_csv_error_cors():
    ds = Datasette(cors=True)
    response = await ds.client.get("/_memory/-/query.csv?sql=select+blah")
    assert response.status_code == 400
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.headers["access-control-allow-origin"] == "*"
    assert response.text == "no such column: blah"


async def test_table_csv_error(ds_client):
    response = await ds_client.get(
        "/fixtures/simple_primary_key.csv?_where=blah&_stream=1"
    )
    assert response.status_code == 400
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == "no such column: blah"


@pytest.mark.parametrize(
    "extension,expected_content_type",
    (
        ("csv", "text/csv; charset=utf-8"),
        ("tsv", "text/tab-separated-values; charset=utf-8"),
    ),
)
async def test_table_csv_tsv_download(ds_client, extension, expected_content_type):
    response = await ds_client.get(f"/fixtures/simple_primary_key.{extension}?_dl=1")
    assert response.status_code == 200
    assert response.headers["content-type"] == expected_content_type
    assert (
        response.headers["content-disposition"]
        == f'attachment; filename="simple_primary_key.{extension}"'
    )


async def test_csv_with_non_ascii_characters(ds_client):
    response = await ds_client.get(
        "/fixtures/-/query.csv?sql=select%0D%0A++%27%F0%9D%90%9C%F0%9D%90%A2%F0%9D%90%AD%F0%9D%90%A2%F0%9D%90%9E%F0%9D%90%AC%27+as+text%2C%0D%0A++1+as+number%0D%0Aunion%0D%0Aselect%0D%0A++%27bob%27+as+text%2C%0D%0A++2+as+number%0D%0Aorder+by%0D%0A++number"
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == "text,number\r\n𝐜𝐢𝐭𝐢𝐞𝐬,1\r\nbob,2\r\n"


async def test_table_csv_stream(ds_client):
    # Without _stream should return header + 100 rows:
    response = await ds_client.get(
        "/fixtures/compound_three_primary_keys.csv?_size=max"
    )
    assert len([b for b in response.content.split(b"\r\n") if b]) == 101
    # With _stream=1 should return header + 1001 rows
    response = await ds_client.get(
        "/fixtures/compound_three_primary_keys.csv?_stream=1"
    )
    assert len([b for b in response.content.split(b"\r\n") if b]) == 1002


async def test_view_csv_stream(ds_client):
    # Without _stream should return header + 100 rows:
    response = await ds_client.get("/fixtures/paginated_view.csv?_size=max")
    assert len([b for b in response.content.split(b"\r\n") if b]) == 101
    # With _stream=1 should paginate through all pages and return header + 202 rows
    response = await ds_client.get("/fixtures/paginated_view.csv?_stream=1")
    lines = [b for b in response.content.split(b"\r\n") if b]
    assert len(lines) == 203
    # Ensure there are no duplicate rows from looping
    assert len(set(lines[1:])) == 202
    assert lines[0] == b"content,content_extra"


async def test_csv_trace(ds_client_with_trace):
    response = await ds_client_with_trace.get(
        "/fixtures/simple_primary_key.csv?_trace=1"
    )
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    soup = Soup(response.text, "html.parser")
    assert (
        soup.find("textarea").text
        == "id,content\r\n1,hello\r\n2,world\r\n3,\r\n4,RENDER_CELL_DEMO\r\n5,RENDER_CELL_ASYNC\r\n"
    )
    assert "select id, content from simple_primary_key" in soup.find("pre").text


async def test_table_csv_stream_does_not_calculate_facets(ds_client_with_trace):
    response = await ds_client_with_trace.get(
        "/fixtures/simple_primary_key.csv?_trace=1"
    )
    soup = Soup(response.text, "html.parser")
    assert "select content, count(*) as n" not in soup.find("pre").text


async def test_table_csv_stream_does_not_calculate_counts(ds_client_with_trace):
    response = await ds_client_with_trace.get(
        "/fixtures/simple_primary_key.csv?_trace=1"
    )
    soup = Soup(response.text, "html.parser")
    assert "select count(*)" not in soup.find("pre").text


async def test_table_tsv(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key.tsv")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == EXPECTED_TABLE_CSV.replace(",", "\t")


async def test_table_tsv_with_labels_and_stream(ds_client):
    response = await ds_client.get("/fixtures/facetable.tsv?_labels=1&_stream=1")
    assert response.status_code == 200
    lines = response.text.split("\r\n")
    assert lines[0].split("\t")[5:7] == ["_city_id", "_city_id_label"]
    # Excel's quoting: values with double quotes in are quoted, quotes doubled
    assert lines[1].split("\t")[8] == '"[""tag1"", ""tag2""]"'
    assert len([line for line in lines if line]) == 16


async def test_custom_sql_tsv_quotes_like_excel(ds_client):
    sql = (
        "select 'plain' as a, 'tab\there' as b, 'line\nbreak' as c,"
        " 'say \"hi\"' as d, 'a,b' as e"
    )
    response = await ds_client.get(
        "/fixtures/-/query.tsv?" + urllib.parse.urlencode({"sql": sql})
    )
    assert response.status_code == 200
    assert response.text == (
        "a\tb\tc\td\te\r\n" 'plain\t"tab\there"\t"line\nbreak"\t"say ""hi"""\ta,b\r\n'
    )


async def test_row_tsv(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key/1.tsv")
    assert response.status_code == 200
    assert response.text == "id\tcontent\r\n1\thello\r\n"


async def test_custom_sql_tsv_blob_columns(ds_client):
    response = await ds_client.get(
        "/fixtures/-/query.tsv?sql=select+rowid,+data+from+binary_data"
    )
    assert response.status_code == 200
    assert response.text.split("\r\n")[1].startswith(
        "1\thttp://localhost/fixtures/-/query.blob?sql=select+rowid,+data+from+binary_data&_blob_column=data&_blob_hash="
    )


async def test_tsv_errors_are_plain_text(ds_client):
    response = await ds_client.get("/fixtures/-/query.tsv?sql=select+blah")
    assert response.status_code == 400
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == "no such column: blah"


async def test_tsv_plugin_renderer_takes_over():
    from datasette import hookimpl
    from datasette.plugins import pm

    class TsvPlugin:
        @hookimpl
        def register_output_renderer(self):
            return {
                "extension": "tsv",
                "render": lambda: Response.text("from the plugin"),
            }

    plugin = TsvPlugin()
    pm.register(plugin, name="tsv_plugin")
    try:
        ds = Datasette(memory=True)
        await ds.invoke_startup()
        db = ds.add_memory_database("tsv_plugin")
        await db.execute_write("create table t (id integer primary key)")
        await db.execute_write("insert into t values (1)")
        for path in ("/tsv_plugin/t.tsv", "/tsv_plugin/-/query.tsv?sql=select+1"):
            response = await ds.client.get(path)
            assert response.text == "from the plugin"
        # The export dialog offers the plugin's tsv instead of the built-in one
        response = await ds.client.get("/tsv_plugin/t")
        soup = Soup(response.text, "html.parser")
        dialog = soup.select_one("#export-dialog")
        assert dialog.select_one('[data-export-format="tsv"]') is None
        assert "/tsv_plugin/t.tsv" in [
            a["href"] for a in dialog.select('a[data-export-action="view"]')
        ]
    finally:
        pm.unregister(plugin, name="tsv_plugin")
