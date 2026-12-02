"""Rows for the sample's 14 tables. The same rows go into both databases.

The sample publishes its row counts, a few rows of five tables (in its test prompts),
notes about the rest, and the result of each of its 58 tests. The published rows are
used, except what the sample does not show: the redacted password hash and the rest of
three shortened book descriptions. The other rows are ours, written to follow the
counts and the notes: no listing is a STORE listing, no customer has a missing name,
every email and ISBN is valid. `compare_report.py` checks the published cells and all 58
published results. That does not make the other rows the sample's.
"""
from __future__ import annotations

from datetime import datetime, timedelta

START = datetime(2025, 1, 1, 9, 0, 0)
PRICES = ("10.95", "13.95", "6.50")


class Stamp(str):
    """A timestamp, or a date when only ten characters long."""


class Blob(str):
    """Binary content as hexadecimal."""


def when(days: int, minutes: int = 0) -> Stamp:
    return Stamp((START + timedelta(days=days, minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S"))


def rows() -> list[tuple[str, tuple[str, ...], list[tuple]]]:
    """(table, columns, rows) in an order that satisfies the foreign keys."""
    named = ("id", "name", "description", "created_on", "updated_on")
    published_rows = 0
    # the first three rows are published, with no creation time
    lookup = lambda pairs: [(i, n, d, None if i <= published_rows else when(i), None)
                            for i, (n, d) in enumerate(pairs, 1)]
    ours = lambda names: [(n, f"{n} books") for n in names]
    published_rows = 3
    conditions = lookup([("New", "Brand new, never used, in perfect condition"),  # published
                         ("Like New", "Looks new but may have been read once or twice"),
                         ("Good", "Shows some signs of wear, may have markings"),
                         *ours(["Acceptable"])])
    published_rows = 0
    book_types = lookup(ours(["Hardcover", "Trade Paperback", "Mass Market Paperback"]))
    published_rows = 3
    genres = lookup([("Biographies", "Non-fiction account of someone's life"),  # published
                     ("Children's Books", "Books for children"),
                     ("History", "Non-fiction about past events"),
                     *ours(["Literature & Fiction", "Mystery & Thriller", "Science Fiction",
                            "Travel", "Self-Help"])])
    publishers = [(i, f"Publisher {i}", f"Publisher number {i}", when(i), None,
                   f"https://publisher{i}.example.com") for i in range(1, 11)]
    # published, except the password hash, which the sample redacts
    customers = [
        (1, "admin", "admin@bobsusedbooks.com", "Admin", "User", "555-999-8888", None,
         Stamp("1980-01-01"), Stamp("2026-10-30 01:53:56.436591"), 1, "ADMIN", 0, 0, 0),
        (2, "johndoe", "john.doe@example.com", "John", "Doe", "555-123-4567", "auth0|123456",
         Stamp("1985-05-15"), Stamp("2026-10-30 01:53:56.447203"), 1, "USER", 0, 0, 0),
        (3, "janedoe", "jane.doe@example.com", "Jane", "Doe", "555-234-5678", "auth0|234567",
         Stamp("1990-10-20"), Stamp("2026-10-30 01:53:56.455661"), 1, "USER", 0, 0, 0)]
    addresses = [(i, f"{i} Main Street", None, "SHIPPING", "Sydney", "NSW", "2000", "AU", i, 1)
                 for i in range(1, 4)]
    # id: title, author, isbn, genre, publisher, type, created, description as far as shown
    published = {
        30: ("The Devil in the White City", "Erik Larson", "9780307408846", 3, 2, 1,
             "2026-10-30 01:53:56.839131",
             "This gripping non-fiction narrative intertwines two remarkable stories set again"),
        31: ("The Nightingale", "Kristin Hannah", "9780312577223", 4, 3, 1,
             "2026-10-30 01:53:56.846624",
             "Set in France during World War II, this powerful novel follows two sisters\u2014one r"),
        32: ("A Gentleman in Moscow", "Amor Towles", "9780670026197", 4, 4, 2,
             "2026-10-30 01:53:56.852888",
             "In 1922, Count Alexander Rostov is sentenced by a Bolshevik tribunal to house ar")}
    first_listings = {  # published: price, quantity, condition, featured, bestseller, new, created
        1: ("10.95", 25, 2, 1, 0, 1, "2026-10-30 01:53:57.004066"),
        2: ("13.95", 3, 3, 0, 1, 0, "2026-10-30 01:53:57.008985"),
        3: ("6.50", 10, 1, 1, 1, 0, "2026-10-30 01:53:57.013576")}
    books, listings, covers = [], [], []
    for i in range(1, 57):
        title, author, isbn, genre, publisher, kind, created, text = published.get(i, (
            f"Book {i:02d}", f"Author {i % 7}", f"97803074{i:05d}", i % 8 + 1, i % 10 + 1,
            i % 3 + 1, str(when(i, i)), f"Description of Book {i:02d}"))
        books.append((i, title, author, isbn, text, None, None,
                      Stamp(created), None, "system", genre, publisher, kind))
        price, quantity, condition, featured, bestseller, new, listed = first_listings.get(i, (
            PRICES[(i - 1) % 3], (i * 7) % 12, i % 4 + 1, 1 if i % 6 == 0 else 0, 0, 0,
            str(when(i, i * 3))))
        listings.append((i, i, 1, price, quantity, condition, 1,
                         "CUSTOMER" if i > 3 and i % 5 == 0 else "SYSTEM",
                         featured, bestseller, new, Stamp(listed), None))
        covers.append((i, Blob(f"89504E47{i:04X}"), "image/png", f"cover-{i}.png", when(i), None))
    return [
        ("conditions", named, conditions),
        ("book_types", named, book_types),
        ("genres", named, genres),
        ("publishers", (*named, "website"), publishers),
        ("customers", ("id", "username", "email", "first_name", "last_name", "phone_number", "sub",
                       "date_of_birth", "created_on", "email_verified", "role", "account_expired",
                       "credentials_expired", "account_locked"), customers),
        ("addresses", ("id", "address_line1", "address_line2", "address_type", "city", "state",
                       "postal_code", "country", "customer_id", "is_default"), addresses),
        ("books", ("id", "title", "author", "isbn", "description", "publish_date", "year",
                   "created_on", "updated_on", "created_by", "genre_id", "publisher_id",
                   "book_type_id"), books),
        ("listings", ("id", "book_id", "seller_id", "price", "quantity", "condition_id", "status",
                      "listing_type", "is_featured", "is_bestseller", "is_new_arrival",
                      "created_on", "updated_on"), listings),
        ("books_cover", ("book_id", "cover_image", "content_type", "file_name", "created_on",
                         "updated_on"), covers),
    ]


def literal(value, engine: str, column: str) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, Blob):
        return f"HEXTORAW('{value}')" if engine == "oracle" else f"decode('{value}', 'hex')"
    if isinstance(value, Stamp):
        if len(value) == 10:
            return f"DATE '{value}'"
        return f"TIMESTAMP '{value}'"
    if isinstance(value, int) or column == "price":
        return str(value)
    return "'" + value.replace("'", "''") + "'"


def statements(engine: str) -> list[str]:
    prefix = "demo."
    return [f"INSERT INTO {prefix}{table} ({', '.join(columns)}) VALUES "
            f"({', '.join(literal(v, engine, c) for c, v in zip(columns, row))})"
            for table, columns, found in rows() for row in found]
