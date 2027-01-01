import json
import subprocess
import sys

import httpx2
import pytest

from datasette.utils.sqlite import sqlite3

from .helpers import (
    expect,
    find_free_port,
    m2m_dialog,
    wait_for_server,
)


@pytest.fixture
def m2m_pill_server(tmp_path):
    """
    movies with actors (role shown by default) and crew (job configured on
    movies; on people, the default: job and department, then "+1")
    """
    db_path = tmp_path / "pills.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table movies (id integer primary key, title text);
        create table people (id integer primary key, name text);
        create table movie_actors (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            role text,
            primary key (movie_id, person_id)
        );
        create table movie_crew (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            job text not null,
            department text,
            credited integer not null default 1,
            primary key (movie_id, person_id)
        );
        -- No extra columns: plain pills only
        create table genres (id integer primary key, name text);
        create table movie_genres (
            movie_id integer not null references movies(id),
            genre_id integer not null references genres(id),
            primary key (movie_id, genre_id)
        );
        insert into genres values (1, 'Horror'), (2, 'Science fiction');
        insert into movie_genres values (1, 1), (1, 2);
        insert into movies values (1, 'Alien'), (2, 'Brazil');
        insert into people values (1, 'Ada Lovelace'), (2, 'Grace Hopper'),
            (3, 'Margaret Hamilton-Smythe');
        insert into movie_actors values (1, 1, 'Lead'), (1, 2, null),
            (2, 3, 'The second assistant to the deputy director of '
                || 'night-time photography, uncredited');
        insert into movie_crew values (1, 1, 'Editor', 'Editing', 1),
            (2, 3, 'Second unit director of photography',
                'Cinematography and lighting for the night-time exteriors', 0),
            (2, 1, '', null, 1);
        """)
        conn.commit()
    finally:
        conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "pills": {
                        "tables": {
                            "movies": {
                                "m2m": [
                                    "movie_actors",
                                    {"name": "movie_crew", "pill_columns": ["job"]},
                                    "movie_genres",
                                ]
                            }
                        }
                    }
                }
            }
        )
    )
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(db_path),
            "--config",
            str(config_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _pill_heights(scope):
    """
    Heights of every pill in ``scope``: plain pills, split pills, and the two
    halves of each split pill
    """
    return scope.evaluate("""(scope) => {
        const height = (el) => el.getBoundingClientRect().height;
        return {
            plain: [...scope.querySelectorAll("a.m2m-item")].map(height),
            split: [...scope.querySelectorAll(".m2m-item-split")].map(height),
            halves: [...scope.querySelectorAll(
                ".m2m-item-split > .m2m-item-label, .m2m-item-split > .m2m-item-extra"
            )].map(height),
        };
    }""")


def assert_one_phone_pill_size(heights, plain=True):
    # Every pill the same height, at least 27px, with each half of a split
    # pill filling it inside its 1px border
    pills = heights["plain"] + heights["split"]
    assert heights["split"] and (heights["plain"] or not plain), heights
    assert max(pills) - min(pills) < 0.5, heights
    assert min(pills) >= 27, heights
    assert all(abs(half - (pills[0] - 2)) < 0.5 for half in heights["halves"]), heights


def _pill_widths(pill):
    "Rendered and full widths, and styles, of the two halves of a split pill"
    return pill.evaluate("""(pill) => {
        const label = pill.querySelector(".m2m-item-label");
        const extra = pill.querySelector(".m2m-item-extra");
        // The values are cut inside their own span, before any "+N"
        const values = extra.querySelector(".m2m-item-values") || extra;
        const cell = pill.closest("td, .row-m2m-items");
        const style = (el) => getComputedStyle(el);
        return {
            pill: pill.getBoundingClientRect().toJSON(),
            cell: cell.getBoundingClientRect().toJSON(),
            label: label.getBoundingClientRect().toJSON(),
            extra: extra.getBoundingClientRect().toJSON(),
            labelShown: label.clientWidth,
            labelFull: label.scrollWidth,
            extraShown: values.clientWidth,
            extraFull: values.scrollWidth,
            extraColor: style(extra).color,
            extraBackground: style(extra).backgroundColor,
            divider: style(extra).borderLeftWidth + " " + style(extra).borderLeftColor,
            labelColor: style(label).color,
            labelBackground: style(label).backgroundColor,
            radius: style(pill).borderTopLeftRadius,
        };
    }""")


@pytest.mark.playwright
@pytest.mark.parametrize("width", (1280, 390))
def test_foreign_key_pills_match_plain_m2m_pills(page, m2m_pill_server, width):
    page.set_viewport_size({"width": width, "height": 900})

    def pill_style(link):
        return link.evaluate("""el => {
            const style = getComputedStyle(el);
            return [style.backgroundColor, style.color, style.borderRadius,
                    style.textDecorationLine, el.getBoundingClientRect().height];
        }""")

    # The same person appears as a related row and as a foreign key on
    # both the table and row pages of the junction table.
    page.goto(f"{m2m_pill_server}pills/movies")
    *expected_style, expected_height = pill_style(
        page.locator('a.m2m-item[href="/pills/people/2"]')
    )
    for path in ("movie_actors", "movie_actors/1,2"):
        page.goto(f"{m2m_pill_server}pills/{path}")
        link = page.locator('a.fk-item[href="/pills/people/2"]')
        assert link.inner_text() == "Grace Hopper"
        *style, height = pill_style(link)
        assert style == expected_style
        # Firefox can report slightly different subpixel heights for identical pills.
        assert height == pytest.approx(expected_height, abs=0.01)


@pytest.mark.playwright
@pytest.mark.parametrize("width", (1280, 390))
def test_m2m_pills_show_extra_column_values(page, m2m_pill_server, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{m2m_pill_server}pills/movies")
    cell = page.locator('td[data-m2m="movie_actors"][data-row-path="1"]')
    # Highest key first; a null role gets a plain pill
    assert cell.locator(".m2m-item").all_text_contents() == [
        "Grace Hopper",
        "Ada LovelaceLead",
    ]
    assert cell.locator("a.m2m-item").all_text_contents() == ["Grace Hopper"]
    ada = cell.locator(".m2m-item-split")
    label = ada.locator(".m2m-item-label")
    extra = ada.locator(".m2m-item-extra")
    assert label.get_attribute("title") == "Ada Lovelace"
    assert extra.get_attribute("title") == "movie_actors row: role: Lead"
    assert ada.is_visible()
    # Configured to show just job: "+2" counts the other two columns
    crew = page.locator('td[data-m2m="movie_crew"][data-row-path="1"] .m2m-item')
    assert crew.all_text_contents() == ["Ada LovelaceEditor+2"]
    assert crew.locator(".m2m-item-extra").get_attribute("title") == (
        "movie_crew row: job: Editor, department: Editing, credited: 1"
    )
    widths = _pill_widths(ada)
    assert widths["labelShown"] == widths["labelFull"]
    assert widths["labelColor"] == "rgb(30, 79, 143)"
    assert widths["labelBackground"] == "rgb(238, 245, 253)"
    assert widths["extraColor"] == "rgb(74, 101, 133)"
    assert widths["extraBackground"] == "rgb(248, 251, 255)"
    assert widths["divider"] == "1px rgb(197, 217, 242)"
    # The two halves side by side inside one rounded outline
    assert widths["label"]["right"] <= widths["extra"]["left"] + 1
    assert widths["radius"] == "999px"
    if width == 390:
        # One pill size on phones, plain or split, in every relationship on
        # the card, and nothing wider than the screen
        card = page.locator('tr[data-row="1"]')
        assert card.locator('td[data-m2m="movie_genres"] a.m2m-item').count() == 2
        assert_one_phone_pill_size(_pill_heights(card))
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        assert widths["pill"]["right"] <= widths["cell"]["right"] + 1
    # The halves link to the related row and to the junction row
    with page.expect_navigation():
        label.click()
    assert page.url == f"{m2m_pill_server}pills/people/1"
    page.go_back()
    with page.expect_navigation():
        extra.click()
    assert page.url == f"{m2m_pill_server}pills/movie_actors/1,1"


@pytest.mark.playwright
def test_m2m_split_pill_halves_highlight_on_their_own(page, m2m_pill_server):
    page.goto(f"{m2m_pill_server}pills/movies/1")
    pill = page.locator('.row-m2m-items[data-m2m="movie_actors"] .m2m-item-split')
    label = pill.locator(".m2m-item-label")
    extra = pill.locator(".m2m-item-extra")

    def styles():
        return pill.evaluate("""(pill) => [".m2m-item-label", ".m2m-item-extra"]
            .map((s) => {
                const style = getComputedStyle(pill.querySelector(s));
                return [style.backgroundColor, style.textDecorationLine,
                    style.outlineStyle];
            })""")

    label.hover()
    assert styles() == [
        ["rgb(219, 233, 251)", "underline", "none"],
        ["rgb(248, 251, 255)", "none", "none"],
    ]
    extra.hover()
    assert styles() == [
        ["rgb(238, 245, 253)", "none", "none"],
        ["rgb(219, 233, 251)", "underline", "none"],
    ]
    page.mouse.move(0, 0)
    # Each half is its own link, with a focus ring when focused from the
    # keyboard. (WebKit on macOS does not Tab to links by default, so this
    # focuses them after a key press.)
    page.keyboard.press("Shift")
    label.focus()
    assert page.evaluate("document.activeElement.className") == "m2m-item-label"
    assert styles()[0] == ["rgb(219, 233, 251)", "underline", "solid"]
    extra.focus()
    assert page.evaluate("document.activeElement.className") == "m2m-item-extra"
    assert styles() == [
        ["rgb(238, 245, 253)", "none", "none"],
        ["rgb(219, 233, 251)", "underline", "solid"],
    ]


@pytest.mark.playwright
@pytest.mark.parametrize("width", (1280, 390))
def test_m2m_pill_long_extra_value_truncates_before_label(page, m2m_pill_server, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{m2m_pill_server}pills/movies")
    pill = page.locator(
        'td[data-m2m="movie_actors"][data-row-path="2"] .m2m-item-split'
    )
    widths = _pill_widths(pill)
    # The value is cut, with the full text in the title
    assert widths["extraShown"] < widths["extraFull"]
    assert "night-time photography, uncredited" in pill.locator(
        ".m2m-item-extra"
    ).get_attribute("title")
    # The pill stays inside its cell
    assert widths["pill"]["right"] <= widths["cell"]["right"] + 1
    if width == 1280:
        # The label is shown in full
        assert widths["labelShown"] == widths["labelFull"]
    else:
        # At phone width the label keeps more room than the value
        assert widths["labelShown"] > widths["extraShown"]
        assert page.evaluate("document.documentElement.scrollWidth") <= width
    # The row page shows the same pill
    page.goto(f"{m2m_pill_server}pills/movies/2")
    pill = page.locator('.row-m2m-items[data-m2m="movie_actors"] .m2m-item-split')
    assert pill.locator(".m2m-item-label").text_content() == (
        "Margaret Hamilton-Smythe"
    )
    widths = _pill_widths(pill)
    assert widths["extraShown"] < widths["extraFull"]
    assert widths["pill"]["right"] <= widths["cell"]["right"] + 1
    if width == 390:
        assert page.evaluate("document.documentElement.scrollWidth") <= width


def _more_widths(pill):
    "Boxes of the halves of a split pill, its values and its '+N'"
    return pill.evaluate("""(pill) => {
        const box = (s) => {
            const el = pill.querySelector(s);
            return el && {...el.getBoundingClientRect().toJSON(),
                shown: el.clientWidth, full: el.scrollWidth,
                weight: getComputedStyle(el).fontWeight};
        };
        return {
            pill: pill.getBoundingClientRect().toJSON(),
            cell: pill.closest("td, .row-m2m-items").getBoundingClientRect().toJSON(),
            label: box(".m2m-item-label"),
            extra: box(".m2m-item-extra"),
            values: box(".m2m-item-values"),
            more: box(".m2m-item-more"),
        };
    }""")


@pytest.mark.playwright
@pytest.mark.parametrize("width", (1280, 390))
def test_m2m_pill_more_for_a_three_column_junction(page, m2m_pill_server, width):
    page.set_viewport_size({"width": width, "height": 900})
    # people shows movie_crew with the default rule: job and department,
    # then "+1" for credited
    page.goto(f"{m2m_pill_server}pills/people")
    cell = page.locator('td[data-m2m="movie_crew"][data-row-path="1"]')
    pills = cell.locator(".m2m-item-split")
    assert pills.all_text_contents() == ["Brazil+1", "AlienEditor · Editing+1"]
    alien = pills.nth(1)
    extra = alien.locator(".m2m-item-extra")
    assert extra.get_attribute("title") == (
        "movie_crew row: job: Editor, department: Editing, credited: 1"
    )
    widths = _more_widths(alien)
    # "+N" in a lighter weight, after the values, inside the right half
    assert widths["more"]["weight"] == "300"
    # Half a pixel of slack: browsers report these edges as floats
    assert widths["values"]["right"] <= widths["more"]["left"] + 0.5
    assert widths["more"]["right"] <= widths["extra"]["right"] + 0.5
    # A link with no values to show: just "+1", a comfortable target
    brazil = pills.nth(0)
    widths = _more_widths(brazil)
    assert widths["values"] is None
    assert widths["extra"]["width"] >= 30
    assert brazil.locator(".m2m-item-extra").get_attribute("title") == (
        "movie_crew row: job: (empty), department: null, credited: 1"
    )
    if width == 390:
        # The "+1"-only half is the same height as the other pills
        assert_one_phone_pill_size(
            _pill_heights(page.locator('tr[data-row="1"]')), plain=False
        )
        assert page.evaluate("document.documentElement.scrollWidth") <= width
    # Long values are cut, but "+1" stays visible at the end
    cell = page.locator('td[data-m2m="movie_crew"][data-row-path="3"]')
    pill = cell.locator(".m2m-item-split")
    widths = _more_widths(pill)
    assert widths["values"]["shown"] < widths["values"]["full"]
    assert widths["more"]["shown"] == widths["more"]["full"]
    assert widths["more"]["width"] > 0
    assert widths["more"]["right"] <= widths["extra"]["right"] + 0.5
    assert widths["pill"]["right"] <= widths["cell"]["right"] + 1
    assert widths["label"]["shown"] == widths["label"]["full"] or width == 390
    if width == 390:
        assert page.evaluate("document.documentElement.scrollWidth") <= width
    # The right half goes to the junction row, "+1" only too
    with page.expect_navigation():
        alien.locator(".m2m-item-extra").click()
    assert page.url == f"{m2m_pill_server}pills/movie_crew/1,1"
    page.go_back()
    with page.expect_navigation():
        page.locator(
            'td[data-m2m="movie_crew"][data-row-path="1"] .m2m-item-extra-more'
        ).click()
    assert page.url == f"{m2m_pill_server}pills/movie_crew/2,1"


@pytest.mark.playwright
@pytest.mark.parametrize("width", (1280, 390))
def test_m2m_pill_more_on_the_row_page(page, m2m_pill_server, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{m2m_pill_server}pills/people/3")
    pill = page.locator('.row-m2m-items[data-m2m="movie_crew"] .m2m-item-split')
    widths = _more_widths(pill)
    assert widths["more"]["shown"] == widths["more"]["full"]
    assert widths["more"]["right"] <= widths["extra"]["right"] + 0.5
    assert widths["pill"]["right"] <= widths["cell"]["right"] + 1
    if width == 390:
        assert widths["values"]["shown"] < widths["values"]["full"]
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        # Related rows: genres (plain pills), actors and crew (split) all
        # the same size
        page.goto(f"{m2m_pill_server}pills/movies/1")
        assert_one_phone_pill_size(_pill_heights(page.locator(".row-m2m")))


def _via_link_styles(link):
    return link.evaluate("""(a) => {
        const style = getComputedStyle(a);
        return [style.color, style.textDecorationLine, style.outlineStyle];
    }""")


@pytest.mark.playwright
def test_m2m_via_link_on_row_page(page, m2m_pill_server):
    page.goto(f"{m2m_pill_server}pills/movies/1")
    heading = page.locator('.row-m2m-relationship[data-m2m="movie_actors"] h3')
    via = heading.locator("a.row-m2m-via")
    assert via.text_content() == "through movie_actors"
    # A quiet link: the muted grey, underlined only on hover and focus
    grey = "rgb(107, 107, 107)"
    assert _via_link_styles(via) == [grey, "none", "none"]
    via.hover()
    assert _via_link_styles(via) == [grey, "underline", "none"]
    page.mouse.move(0, 0)
    page.keyboard.press("Shift")
    via.focus()
    assert _via_link_styles(via) == [grey, "underline", "solid"]
    # It goes to the junction table, filtered to this movie's links
    with page.expect_navigation():
        via.click()
    assert page.url == f"{m2m_pill_server}pills/movie_actors?movie_id=1"
    assert page.locator("table.rows-and-columns tbody tr").count() == 2
    # Visited, it is still the same grey: never the green of visited links
    page.go_back()
    via = page.locator(
        '.row-m2m-relationship[data-m2m="movie_actors"] h3 a.row-m2m-via'
    )
    assert _via_link_styles(via)[0] == grey
    via.hover()
    assert _via_link_styles(via)[0] == grey


@pytest.mark.playwright
def test_m2m_via_link_in_table_heading(page, m2m_pill_server):
    page.goto(f"{m2m_pill_server}pills/movies")
    via = page.locator('th[data-m2m="movie_crew"] a.m2m-via')
    # The link does not make the heading look like a column with a menu
    assert page.locator("th[data-m2m] .column-menu-trigger").count() == 0
    assert page.locator('th[data-column="title"] .column-menu-trigger').count() == 1
    grey = "rgb(92, 92, 92)"
    assert _via_link_styles(via) == [grey, "none", "none"]
    via.hover()
    assert _via_link_styles(via) == [grey, "underline", "none"]
    page.mouse.move(0, 0)
    page.keyboard.press("Shift")
    via.focus()
    assert _via_link_styles(via) == [grey, "underline", "solid"]
    with page.expect_navigation():
        via.click()
    assert page.url == f"{m2m_pill_server}pills/movie_crew"
    page.go_back()
    via = page.locator('th[data-m2m="movie_crew"] a.m2m-via')
    assert _via_link_styles(via)[0] == grey


@pytest.mark.playwright
def test_m2m_split_pills_for_a_repeated_pair(page, m2m_server):
    # ursula reviewed movie 1 twice: a pill for each review, counted once
    page.goto(f"{m2m_server}m2m/movies/1")
    section = page.locator('.row-m2m-relationship[data-m2m="reviews"]')
    pills = section.locator(".m2m-item-split")
    assert pills.count() == 3
    assert pills.locator(".m2m-item-label").all_text_contents() == [
        "victor",
        "ursula",
        "ursula",
    ]
    assert [
        pills.nth(i).locator(".m2m-item-extra").get_attribute("href") for i in range(3)
    ] == ["/m2m/reviews/3", "/m2m/reviews/1", "/m2m/reviews/2"]
    assert pills.nth(1).locator(".m2m-item-extra").text_content() == (
        "2 · First impression: not for me."
    )
    assert section.locator(".row-m2m-total").text_content() == "2 total"
    with page.expect_navigation():
        pills.nth(2).locator(".m2m-item-extra").click()
    assert page.url == f"{m2m_server}m2m/reviews/2"
    # The same on the table page
    page.goto(f"{m2m_server}m2m/movies")
    cell = page.locator('td[data-m2m="reviews"][data-row-path="1"]')
    assert cell.locator(".m2m-item-split").count() == 3
    assert cell.get_attribute("data-m2m-total") == "2"


@pytest.mark.playwright
def test_m2m_edit_dialog_keeps_long_values(page, m2m_server):
    # The department is longer than the 100 characters the table and row
    # pages show, so the edit form must get it in full, or saving a change
    # to the job would cut it short
    def crew_row():
        return httpx2.get(f"{m2m_server}m2m/movie_crew/2,4.json?_shape=objects").json()[
            "rows"
        ][0]

    department = crew_row()["department"]
    assert len(department) > 100
    # The row page shows it cut short
    page.goto(f"{m2m_server}m2m/movies/2")
    assert department not in page.content()
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/2")
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    chip = crew.locator(".m2m-chip[data-key='4']")
    chip.locator(".m2m-chip-edit").click()
    form = crew.locator(".m2m-chip-form")
    assert form.locator("[name=department]").input_value() == department
    form.locator("input[name=job]").fill("Best boy")
    form.locator(".m2m-chip-form-done").click()
    dialog.locator('input[name="title"]').fill("Brazil (1985)")
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    row = crew_row()
    assert (row["job"], row["department"]) == ("Best boy", department)
    title = httpx2.get(f"{m2m_server}m2m/movies/2.json?_shape=objects").json()
    assert title["rows"][0]["title"] == "Brazil (1985)"


@pytest.fixture
def m2m_class_server(tmp_path):
    "Real columns called m2m and m2m-post_tags next to a post_tags relationship"
    db_path = tmp_path / "classes.db"
    conn = sqlite3.connect(db_path)
    long_value = "\n".join(f"Line {i} of a long value" for i in range(12))
    try:
        conn.executescript("""
        create table posts (
            id integer primary key, m2m text, [m2m-post_tags] text
        );
        create table tags (id integer primary key, name text);
        create table post_tags (
            post_id integer references posts(id),
            tag_id integer references tags(id),
            primary key (post_id, tag_id)
        );
        insert into tags values (1, 'red');
        insert into post_tags values (1, 1);
        """)
        conn.execute("insert into posts values (1, ?, ?)", [long_value, long_value])
        conn.commit()
    finally:
        conn.close()
    port = find_free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "datasette", str(db_path), "--port", str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        process.wait()


@pytest.mark.playwright
def test_m2m_classes_do_not_style_real_columns(page, m2m_class_server):
    page.goto(f"{m2m_class_server}classes/posts")

    def border(selector):
        return page.locator(selector).first.evaluate(
            "node => getComputedStyle(node).borderLeftStyle"
        )

    relationship = 'td[data-m2m="post_tags"]'
    assert border(relationship) == "dashed"
    assert border('th[data-m2m="post_tags"]') == "dashed"
    for column in ("m2m", "m2m-post_tags"):
        assert border(f'td[data-column="{column}"], td.col-{column}') != "dashed"
        assert border(f'th[data-column="{column}"]') != "dashed"
    # Both real columns are clamped like any long value, the relationship
    # is not
    expect(page.locator("table.rows-and-columns .long-value")).to_have_count(2)
    assert page.locator(f"{relationship} .long-value").count() == 0
    # Phone-sized cards: each cell is labelled with its own name
    page.set_viewport_size({"width": 390, "height": 800})
    labels = page.evaluate(
        """() => [...document.querySelectorAll('tr[data-row="1"] td')].map(
            td => getComputedStyle(td, '::before').content)"""
    )
    assert '"m2m"' in labels
    assert '"m2m-post_tags"' in labels
    assert '"tags (via post_tags)"' in labels
    assert page.locator(f"{relationship} .m2m-item").inner_text() == "red"


@pytest.fixture
def m2m_memberships_server(tmp_path):
    # A junction table with extra columns whose primary key is its own id,
    # with a unique index on the pair
    db_path = tmp_path / "teams.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table users (id integer primary key, name text);
        create table teams (id integer primary key, name text);
        create table memberships (
            id integer primary key,
            user_id integer not null references users(id),
            team_id integer not null references teams(id),
            role text,
            unique (user_id, team_id)
        );
        insert into users values (1, 'ada');
        insert into teams values (1, 'red'), (2, 'blue');
        insert into memberships values (10, 1, 1, 'lead');
        """)
        conn.commit()
    finally:
        conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "teams": {
                        "permissions": {
                            "insert-row": True,
                            "update-row": True,
                            "delete-row": True,
                        }
                    }
                }
            }
        )
    )
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(db_path),
            "--config",
            str(config_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@pytest.mark.playwright
def test_m2m_edit_dialog_unique_pair_junction_with_its_own_id(
    page, m2m_memberships_server
):
    server = m2m_memberships_server
    dialog = m2m_dialog(page, f"{server}teams/users/1")
    field = dialog.locator('.row-edit-m2m-field[data-m2m="memberships"]')
    chip = field.locator(".m2m-chip[data-key='1']")
    assert chip.locator(".m2m-chip-label").inner_text() == "red · lead"
    # Change the role of the existing link
    chip.locator(".m2m-chip-edit").click()
    form = field.locator(".m2m-chip-form")
    form.locator("input[name=role]").fill("owner")
    form.locator(".m2m-chip-form-done").click()
    # And add a link with a role
    field.locator(".m2m-editor-input").click()
    page.keyboard.type("blu")
    field.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    field.locator(".m2m-chip-form").wait_for()
    page.keyboard.type("guest")
    page.keyboard.press("Enter")
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    rows = httpx2.get(
        f"{server}teams/memberships.json",
        params={"_shape": "array", "_sort": "id"},
    ).json()
    assert [(r["id"], r["team_id"], r["role"]) for r in rows] == [
        (10, 1, "owner"),
        (11, 2, "guest"),
    ]
