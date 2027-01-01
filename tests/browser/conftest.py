"""Fixtures shared by the Playwright tests in this directory.

Fixtures used by only one test module live in that module.
"""

import json
import subprocess
import sys

import pytest

from datasette.utils.sqlite import sqlite3

from .helpers import (
    find_free_port,
    start_datasette_server,
    wait_for_server,
)


@pytest.fixture
def datasette_server(tmp_path):
    yield from start_datasette_server(tmp_path)


@pytest.fixture
def m2m_server(tmp_path):
    db_path = tmp_path / "m2m.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table movies (id integer primary key, title text);
        create table genres (slug text primary key, name text);
        create table people (id integer primary key, name text);
        create table movie_genres (
            movie_id integer not null references movies(id),
            genre_slug text not null references genres(slug),
            primary key (movie_id, genre_slug)
        );
        create table movie_actors (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            role text,
            primary key (movie_id, person_id)
        );
        -- Junction tables with extra columns: one required, and one that
        -- can link the same pair more than once
        create table users (id integer primary key, name text);
        create table movie_crew (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            job text not null,
            department text,
            credited integer not null default 1,
            primary key (movie_id, person_id)
        );
        create table reviews (
            id integer primary key,
            movie_id integer references movies(id),
            user_id integer references users(id),
            stars integer,
            body text
        );
        -- So that reviews is detected on users, read-only
        create index reviews_user on reviews(user_id);
        -- Self-referential, on people
        create table follows (
            follower_id integer references people(id),
            followed_id integer references people(id),
            primary key (follower_id, followed_id)
        );
        -- Not junction tables. The delete dialog offers to clear
        -- trailers.movie_id; screenings.movie_id can't be blank, and
        -- posters can't be updated, so it warns about those
        create table trailers (
            id integer primary key,
            movie_id integer references movies(id),
            url text
        );
        create table screenings (
            id integer primary key,
            movie_id integer not null references movies(id),
            cinema text
        );
        create table posters (
            id integer primary key,
            movie_id integer references movies(id),
            url text
        );
        insert into movies values (1, 'Alien'), (2, 'Brazil');
        insert into trailers values (1, 1, 'https://example.com/1'),
            (2, 1, 'https://example.com/2');
        insert into screenings values (1, 1, 'Odeon');
        insert into posters values (1, 1, 'https://example.com/p1');
        insert into genres values ('horror', 'Horror'), ('comedy', 'Comedy'),
            ('drama', 'Drama');
        insert into movie_genres values (1, 'horror');
        with recursive n(i) as (select 1 union all select i + 1 from n where i < 300)
        insert into people select i, 'Person ' || i from n;
        with recursive n(i) as (select 1 union all select i + 1 from n where i < 300)
        insert into movie_actors (movie_id, person_id) select 2, i from n;
        insert into movie_actors values (1, 1, 'Lead'), (1, 2, null);
        insert into movie_crew (movie_id, person_id, job, department)
            values (1, 3, 'Editor', 'Editorial');
        -- Longer than the 100 characters shown on the table and row pages
        insert into movie_crew (movie_id, person_id, job, department)
            values (2, 4, 'Grip', 'The department of '
                || replace(hex(zeroblob(40)), '00', 'very ') || 'long names');
        -- Person 5 follows themself, so (5, 5) is in both directions
        insert into follows values (5, 5), (5, 6), (7, 5);
        insert into users values (1, 'ursula'), (2, 'victor');
        insert into reviews values
            (1, 1, 1, 2, 'First impression: not for me.'),
            (2, 1, 1, 5, 'Second viewing: I was wrong.'),
            (3, 1, 2, 4, 'A long review that goes on and on about the '
                || 'lighting, the sound design and the ending.');
        """)
        conn.commit()
    finally:
        conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "m2m": {
                        "permissions": {
                            "insert-row": True,
                            "update-row": True,
                            "delete-row": True,
                        },
                        "tables": {
                            "movies": {
                                "m2m": [
                                    "movie_genres",
                                    "movie_actors",
                                    "movie_crew",
                                    "reviews",
                                ]
                            },
                            "posters": {"permissions": {"update-row": False}},
                        },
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
