import argparse
import io
import os
import logging
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from html.parser import HTMLParser
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from urllib.parse import quote, urlparse
from zipfile import ZipFile

from pypdf import PdfReader

from .classes import Entry, Feed, Link

logger = logging.getLogger(__name__)

# Filename constants
FEED_FILENAME = "index.xml"
STYLE_FILENAME = "style.xsl"

# Constants for use in the dict we build up, for conversion to xml
NAME = "NAME"
CHILDREN = "CHILDREN"
NAMESPACE = "NAMESPACE"

# URIs for the opds links
ACQUISITION = "http://opds-spec.org/acquisition"
IMAGE = "http://opds-spec.org/image"
# TODO: /image/thumbnail

# Attributes to go into each opds link, based on the filename ending
FORMATS = {
    "_advanced.epub": {
        "title": "Advanced epub (not fully supported)",
        "type": "application/epub+zip",
        "rel": ACQUISITION,
    },
    ".kepub.epub": {
        "title": "kepub (Kobo)",
        "type": "application/kepub+zip",
        "rel": ACQUISITION,
    },
    ".epub": {
        "title": "Compatible epub (most devices)",
        "type": "application/epub+zip",
        "rel": ACQUISITION,
    },
    ".azw3": {
        "title": "azw3 (Kindle)",
        "type": "application/x-mobipocket-ebook",
        "rel": ACQUISITION,
    },
    ".mobi": {
        "title": "mobi (old format)",
        "type": "application/x-mobipocket-ebook",
        "rel": ACQUISITION,
    },
    "_cropped.pdf": {
        "title": "Cropped pdf",
        "type": "application/pdf",
        "rel": ACQUISITION,
    },
    ".pdf": {
        "title": "pdf",
        "type": "application/pdf",
        "rel": ACQUISITION,
    },
    ".html": {
        "title": "html (read in browser)",
        "type": "text/html",
        "rel": ACQUISITION,
    },
    ".txt": {
        "title": "txt (plaintext)",
        "type": "text/plain",
        "rel": ACQUISITION,
    },
    ".jpg": {
        "type": "image/jpeg",
        "rel": IMAGE,
    },
    ".png": {
        "type": "image/png",
        "rel": IMAGE,
    },
    ".gif": {
        "type": "image/gif",
        "rel": IMAGE,
    },
}
FORMATS[".htm"] = FORMATS[".html"]
FORMATS[".jpeg"] = FORMATS[".jpg"]
FORMATS[""] = {"type": "unknown"}


def force_trailing_slash(path: str) -> str:
    if not path.endswith("/"):
        return path + "/"
    return path


def timestamp_now() -> datetime:
    """Get the UTC ISO-8601 timestamp for the current time."""
    return datetime.now(UTC).replace(microsecond=0)


def timestamp(f: Path) -> datetime:
    """Get the UTC ISO-8601 timestamp for the given path's last update time."""
    return datetime.fromtimestamp(f.stat().st_mtime, UTC)


class HTMLFilter(HTMLParser):
    text = ""

    def handle_data(self, data: str) -> None:
        self.text += data


def filter_html(text: str) -> str:
    """Given a string, attempt to sensibly remove html formatting and return plain text."""
    if "<" in text or "&lt;" in text:
        f = HTMLFilter()
        f.feed(text)
        return f.text
    return text


def get_pdf_metadata(path: Path) -> dict[str, str]:
    """Get appropriate metadata from the pdf at the given filepath."""
    reader = PdfReader(path)
    info = reader.metadata

    if info is None:
        return {}

    meta = {}
    for key, tag in [("/Author", "author"), ("/Title", "title")]:
        if key in info:
            meta[tag] = str(info[key])

    return meta


def get_epub_metadata(path: Path) -> dict[str, str]:
    """Get appropriate metadata from the epub at the given filepath."""
    meta = {}

    with ZipFile(path, "r") as z:
        # Find the opf path
        container = ET.fromstring(z.read("META-INF/container.xml"))
        rootfile = container.find(
            ".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile"
        )
        assert rootfile is not None
        opf_path = rootfile.get("full-path")

        # Parse the opf file
        assert opf_path is not None
        opf_text = z.read(opf_path)

        assert opf_text is not None
        opf = ET.fromstring(opf_text)

        # OPF uses namespaces, so define them
        NS = {
            "dc": "http://purl.org/dc/elements/1.1/",
            "opf": "http://www.idpf.org/2007/opf",
        }

        # Extract the metadata we want
        for key, tag in [
            ("title", "title"),
            ("creator", "author"),
            ("description", "content"),
        ]:
            el = opf.find(f".//dc:{key}", namespaces=NS)
            if el is not None and el.text:
                meta[tag] = el.text.strip()

    return meta


def make_tree(directory: Path, url: str, feed_title: str, feed_author: str) -> Feed:
    """Look through the given directory and return a dict representing an opds feed for its contents."""
    # Normalise url
    url = force_trailing_slash(url)

    # Dictionaries holding information for each book
    entries = {}

    # Explore the directory looking for book files
    for f in sorted(directory.iterdir()):
        if f.is_file():
            # Get the attributes for this file type
            for ending, attributes in FORMATS.items():
                if f.name.endswith(ending):
                    # Files apply to the same book if they have the same stem
                    stem = f.name[: -len(ending)]
                    break

            # Skip if not a recognised file
            if ending == "":
                logger.info("Ignored file %s", f.name)
                continue

            # New book? Add an entry
            if stem not in entries:
                entries[stem] = Entry(url, stem)
            entry = entries[stem]

            # Add this file as a link under the appropriate book
            entry.links.append(Link(url + quote(f.name), attributes))

            # Keep the latest modified time for this book
            entry.updated = max(entry.updated, timestamp(f))

            # Extract book metadata from the file if possible
            if f.name.lower().endswith(".pdf"):
                meta = get_pdf_metadata(f.resolve())
            elif f.name.lower().endswith(".epub"):
                meta = get_epub_metadata(f.resolve())
            else:
                meta = {}

            # Insert the metadata into the entry
            if "title" in meta:
                entry.title = meta["title"]
            if "author" in meta:
                entry.author_names = [meta["author"]]
            if "content" in meta:
                entry.content = filter_html(meta["content"])

    # Add metadata for the whole feed
    return Feed(
        feed_id=url + FEED_FILENAME,
        updated=timestamp_now(),
        title=feed_title,
        author_names=[feed_author],
        url=url,
        entries=list(entries.values()),
    )


def generate_xml(feed: Feed, outfile: Path) -> None:
    ET.register_namespace("", "http://www.w3.org/2005/Atom")
    ET.register_namespace("opds", "http://opds-spec.org/2010/catalog")
    ET.register_namespace("dcterms", "http://purl.org/dc/terms/")

    root = feed.to_xml_element()

    # <?xml-stylesheet type="text/xsl" href="style.xsl"?>
    xslt_line = f"""<?xml-stylesheet type="text/xsl" href="{STYLE_FILENAME}"?>"""

    tree = ET.ElementTree(root)
    ET.indent(tree)
    buffer = io.BytesIO()
    tree.write(buffer, encoding="UTF-8", xml_declaration=True)
    lines = buffer.getvalue().decode("UTF-8").splitlines()
    lines.insert(1, xslt_line)
    with outfile.open("w") as f:
        f.write("\n".join(lines))
    logger.info("Wrote file to %s", outfile)


def copy_file(source: Traversable, target: Path) -> None:
    content = source.read_bytes()
    target.write_bytes(content)
    logger.info("Wrote file to %s", target)


def main() -> None:
    # Handle arguments
    parser = argparse.ArgumentParser(
        prog="quickopds",
        description="Statically generate an opds ebook feed for a directory",
    )
    parser.add_argument(
        "directory",
        default=".",
        help="path to the local directory containing the ebooks (default current working directory)",
        nargs="?",
        type=force_trailing_slash,
    )
    parser.add_argument(
        "--url",
        default="https://example.com/ebooks",
        help="url where the feed will be hosted (default https://example.com/ebooks)",
        type=force_trailing_slash,
    )
    parser.add_argument(
        "--title",
        default="My ebook catalog",
        help="title for the feed (default 'My ebook catalog')",
    )
    parser.add_argument(
        "--author",
        default="quickopds",
        help="named owner of the feed (default 'quickopds')",
    )
    args = parser.parse_args()

    # Normalise paths
    directory_path = Path(args.directory)
    directory_url = args.url
    feed_title = args.title
    feed_author = args.author

    # Compute path to feed file
    feed_path = directory_path.joinpath(FEED_FILENAME)

    # Create feed file
    tree_dict = make_tree(Path(directory_path), directory_url, feed_title, feed_author)
    generate_xml(tree_dict, feed_path)

    # Copy xsl style file
    style_file = resources.files("quickopds").joinpath(STYLE_FILENAME)
    copy_file(style_file, directory_path.joinpath(STYLE_FILENAME))


if __name__ == "__main__":
    main()
