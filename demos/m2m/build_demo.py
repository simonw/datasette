"""
Build demos/m2m/m2m.db, a database for trying out the many-to-many prototype.

    uv run python demos/m2m/build_demo.py

Covers: a plain junction with a compound primary key, two junctions between
the same pair of tables, junctions with extra columns (one optional, one required), a junction with
its own integer primary key, a self-referential junction, text primary keys,
two unlinked tables to try creating relationships with (awards, studios),
a row with 10,000 related rows, one with 11,000 (past the count cap), one with 300, and a table that has two
foreign keys but is NOT a simple junction (reviews): it is shown read-only on
users, and configured, so it can be edited, on movies.
"""

import pathlib
import random
import sqlite3

path = pathlib.Path(__file__).parent / "m2m.db"
path.unlink(missing_ok=True)
db = sqlite3.connect(path)
r = random.Random(42)

db.executescript("""
create table movies (id integer primary key, title text, year integer);
create table people (id integer primary key, name text);
create table genres (slug text primary key, name text);
create table tags (id integer primary key, tag text);
create table users (id integer primary key, username text);

-- compound primary key junction with a payload column
create table movie_actors (
    movie_id integer not null references movies(id),
    person_id integer not null references people(id),
    role text,
    primary key (movie_id, person_id)
);
-- extra columns, one of them required: adding a link has to supply "job"
create table movie_crew (
    movie_id integer not null references movies(id),
    person_id integer not null references people(id),
    job text not null,
    department text,
    credited integer not null default 1,
    primary key (movie_id, person_id)
);
create index movie_crew_person on movie_crew(person_id);
-- second junction between the same pair of tables
create table movie_directors (
    movie_id integer not null references movies(id),
    person_id integer not null references people(id),
    primary key (movie_id, person_id)
);
-- text primary key on the far side
create table movie_genres (
    movie_id integer not null references movies(id),
    genre_slug text not null references genres(slug),
    primary key (movie_id, genre_slug)
);
-- junction with its own integer primary key, no compound key
create table movie_tags (
    id integer primary key,
    movie_id integer references movies(id),
    tag_id integer references tags(id)
);
create index movie_tags_movie on movie_tags(movie_id);
create index movie_tags_tag on movie_tags(tag_id);
-- self-referential junction
create table related_movies (
    movie_id integer not null references movies(id),
    related_id integer not null references movies(id),
    primary key (movie_id, related_id)
);
-- NOT a simple junction: two foreign keys plus real content
create table reviews (
    id integer primary key,
    movie_id integer references movies(id),
    user_id integer references users(id),
    stars integer,
    body text
);
-- Tables like reviews are only detected when the foreign key is indexed
create index reviews_movie on reviews(movie_id);
create index reviews_user on reviews(user_id);
create index movie_actors_person on movie_actors(person_id);
create index movie_directors_person on movie_directors(person_id);
create index movie_genres_genre on movie_genres(genre_slug);
-- Not linked to anything yet: for trying out "Add relationship" in the
-- alter table dialog, for example people <-> awards
create table awards (id integer primary key, name text);
create table studios (id integer primary key, name text, founded integer);
""")

adjectives = "Silent Crimson Last Electric Hollow Midnight Golden Broken Distant Paper Iron Velvet Burning Frozen Secret".split()
nouns = "Harbor Orchard Signal Empire Garden Mirror Highway Winter Lantern Machine River Carnival Atlas Echo Kingdom".split()
first = "Ada Grace Alan Linus Barbara Ken Margaret Dennis Edsger Radia Guido Anita Tim Hedy Claude Joan Donald Frances".split()
last = "Lovelace Hopper Turing Torvalds Liskov Thompson Hamilton Ritchie Dijkstra Perlman Rossum Borg Lee Lamarr Shannon Clarke Knuth Allen".split()

movies = [
    (i, f"The {r.choice(adjectives)} {r.choice(nouns)}", r.randint(1950, 2026))
    for i in range(1, 41)
]
movies.append((41, "Cast of Thousands", 1999))
movies.append((42, "The Ensemble", 2011))
movies.append((43, "Nobody Is In This One", 2020))
movies.append((44, "Cast of Eleven Thousand", 2024))
db.executemany("insert into movies values (?, ?, ?)", movies)

people = [(i, f"{r.choice(first)} {r.choice(last)} {i}") for i in range(1, 12001)]
db.executemany("insert into people values (?, ?)", people)

genres = [
    (n.lower().replace(" ", "-"), n)
    for n in [
        "Drama",
        "Comedy",
        "Science Fiction",
        "Horror",
        "Documentary",
        "Film Noir",
        "Musical",
        "Western",
    ]
]
db.executemany("insert into genres values (?, ?)", genres)
tag_names = "cult-classic slow-burn heist road-trip time-travel one-take black-and-white ensemble remake sequel based-on-a-book twist-ending found-footage cyberpunk coming-of-age courtroom space dystopia".split()
db.executemany("insert into tags values (?, ?)", list(enumerate(tag_names, 1)))
db.executemany(
    "insert into users values (?, ?)", [(i, f"user{i}") for i in range(1, 21)]
)

review_bodies = [
    "A slow start, but the last half hour is extraordinary and worth the wait.",
    "Beautifully shot. I have no idea what it was about.",
    "Saw it twice in one weekend.",
    "The score does most of the work here.",
]
roles = ["Lead", "Supporting", "Cameo", "Narrator", None]
jobs = [
    ("Cinematographer", "Camera"),
    ("Editor", "Editorial"),
    ("Composer", "Music"),
    ("Gaffer", "Lighting"),
    ("Costume designer", None),
    ("Stunt coordinator", "Stunts"),
]
for movie_id in range(1, 41):
    for person_id in r.sample(range(1, 200), r.randint(0, 9)):
        db.execute(
            "insert into movie_actors values (?, ?, ?)",
            (movie_id, person_id, r.choice(roles)),
        )
    for person_id in r.sample(range(1, 60), r.randint(1, 2)):
        db.execute("insert into movie_directors values (?, ?)", (movie_id, person_id))
    for person_id in r.sample(range(300, 400), r.randint(0, 4)):
        job, department = r.choice(jobs)
        db.execute(
            "insert into movie_crew values (?, ?, ?, ?, ?)",
            (movie_id, person_id, job, department, r.choice([1, 1, 1, 0])),
        )
    for slug, _ in r.sample(genres, r.randint(1, 3)):
        db.execute("insert into movie_genres values (?, ?)", (movie_id, slug))
    for tag_id in r.sample(range(1, len(tag_names) + 1), r.randint(0, 7)):
        db.execute(
            "insert into movie_tags (movie_id, tag_id) values (?, ?)",
            (movie_id, tag_id),
        )
    for related_id in r.sample(range(1, 41), r.randint(0, 3)):
        if related_id != movie_id:
            db.execute(
                "insert or ignore into related_movies values (?, ?)",
                (movie_id, related_id),
            )
    for user_id in r.sample(range(1, 21), r.randint(0, 4)):
        db.execute(
            "insert into reviews (movie_id, user_id, stars, body) values (?, ?, ?, ?)",
            (movie_id, user_id, r.randint(1, 5), r.choice(review_bodies)),
        )
# One user reviewed the same movie twice, so reviews is not unique on the pair
db.execute(
    "insert into reviews (movie_id, user_id, stars, body) values (40, 1, 2, 'First impression: not for me.')"
)
db.execute(
    "insert into reviews (movie_id, user_id, stars, body) values (40, 1, 5, 'Second viewing: I was wrong.')"
)
# 10,000 actors in one movie, 300 in another
db.executemany(
    "insert into movie_actors values (41, ?, 'Extra')",
    [(i,) for i in range(1001, 11001)],
)
db.executemany(
    "insert into movie_actors values (42, ?, 'Supporting')",
    [(i,) for i in range(200, 500)],
)
# 11,000 actors: past the 10,000 cap on counts
db.executemany(
    "insert into movie_actors values (44, ?, 'Extra')", [(i,) for i in range(1, 11001)]
)
db.execute("insert into movie_directors values (41, 1)")
db.execute("insert into movie_genres values (41, 'drama')")
db.executemany(
    "insert into awards (name) values (?)",
    [
        (name,)
        for name in (
            "Best Picture",
            "Best Director",
            "Best Actor",
            "Best Actress",
            "Best Supporting Actor",
            "Best Supporting Actress",
            "Best Original Screenplay",
            "Best Cinematography",
            "Best Editing",
            "Best Original Score",
        )
    ],
)
db.executemany(
    "insert into studios (name, founded) values (?, ?)",
    [
        ("Harbor Light Pictures", 1921),
        ("Crimson Atlas Films", 1948),
        ("Paper Lantern Studios", 1977),
        ("Velvet Echo Productions", 1994),
        ("Iron Orchard Media", 2009),
    ],
)
db.commit()
db.execute("analyze")
db.commit()
print(path)
