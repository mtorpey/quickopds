"""Main module for generating an OPDS feed from a directory containing ebooks.

The entry point is the main function, which parses command-line argument and outputs a
complete OPDS feed file and style file to that directory.
"""

import argparse
import datetime as dt
import html.parser
import importlib.resources
import io
import logging
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from importlib.resources.abc import Traversable
from pathlib import Path

import defusedxml.ElementTree
import pypdf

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


def force_trailing_slash(url: str) -> str:
    """Return the given URL with a trailing slash appended if missing."""
    if not url.endswith("/"):
        return url + "/"
    return url


def timestamp_now() -> dt.datetime:
    """Return the current time in UTC."""
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


def timestamp(f: Path) -> dt.datetime:
    """Return the given path's last update time in UTC."""
    return dt.datetime.fromtimestamp(f.stat().st_mtime, dt.UTC)


def filter_html(text: str) -> str:
    """Attempt to sensibly remove html formatting and return plain text."""

    class HTMLFilter(html.parser.HTMLParser):
        text = ""

        def handle_data(self, data: str) -> None:
            self.text += data

    if "<" in text or "&lt;" in text:
        f = HTMLFilter()
        f.feed(text)
        return f.text
    return text


def get_pdf_metadata(path: Path) -> dict[str, str]:
    """Get appropriate metadata from the pdf at the given filepath."""
    reader = pypdf.PdfReader(path)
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

    with zipfile.ZipFile(path, "r") as z:
        # Find the opf path
        container = defusedxml.ElementTree.fromstring(z.read("META-INF/container.xml"))
        rootfile = container.find(
            ".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile",
        )
        assert rootfile is not None
        opf_path = rootfile.get("full-path")
        assert opf_path is not None

        # Parse the file
        opf_text = z.read(opf_path)
        opf = defusedxml.ElementTree.fromstring(opf_text)

        # OPF uses namespaces, so define them
        namespaces = {
            "dc": "http://purl.org/dc/elements/1.1/",
            "opf": "http://www.idpf.org/2007/opf",
        }

        # Extract the metadata we want
        for key, tag in [
            ("title", "title"),
            ("creator", "author"),
            ("description", "content"),
        ]:
            el = opf.find(f".//dc:{key}", namespaces=namespaces)
            if el is not None and el.text:
                meta[tag] = el.text.strip()

    return meta


def add_metadata_from_file(entry: Entry, path: Path) -> None:
    """Extract metadata from the given path and insert it into the given entry object.

    This attempts to extract a few important pieces of metadata, and ignores the rest.
    """
    # Keep the latest modified time for this book
    entry.updated = max(entry.updated, timestamp(path))

    # Extract book metadata from the file if possible
    name = path.name.lower()
    if name.endswith(".pdf"):
        meta = get_pdf_metadata(path)
    elif name.endswith(".epub"):
        meta = get_epub_metadata(path)
    else:
        meta = {}

    # Insert the metadata into the entry
    if "title" in meta:
        entry.title = meta["title"]
    if "author" in meta:
        entry.author_names = [meta["author"]]
    if "content" in meta:
        entry.content = filter_html(meta["content"])


def make_tree(directory: Path, url: str, feed_title: str, feed_author: str) -> Feed:
    """Return an OPDS feed object for this directory's contents."""
    # Dictionaries holding information for each book
    entries = {}

    # Explore the directory looking for book files
    for path in sorted(path for path in directory.iterdir() if path.is_file()):
        path.resolve()

        # Get the attributes for this file type
        for ending, attr in FORMATS.items():
            if path.name.endswith(ending):
                # Files apply to the same book if they have the same stem
                stem = path.name[: -len(ending)]
                attributes = attr
                break

        # Skip if not a recognised file
        if ending == "":
            logger.info("Ignored file %s", path.name)
            continue

        # New book? Add an entry
        if stem not in entries:
            entries[stem] = Entry(url, stem)
        entry = entries[stem]

        # Add this file as a link under the appropriate book
        entry.links.append(Link(url + urllib.parse.quote(path.name), attributes))

        add_metadata_from_file(entry, path)

    # Add metadata for the whole feed
    return Feed(
        feed_id=url + FEED_FILENAME,
        updated=timestamp_now(),
        title=feed_title,
        author_names=[feed_author],
        base_url=url,
        entries=list(entries.values()),
    )


def generate_xml(feed: Feed, outfile: Path) -> None:
    """Render feed as an XML document at the location given by outfile.

    The feed will be the root element of the document. There will also be appropriate
    headers including a reference to the xsl file that allows the feed to be rendered as
    HTML.
    """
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
    """Copy the source file to the target location."""
    content = source.read_bytes()
    target.write_bytes(content)
    logger.info("Wrote file to %s", target)


class CliArgs(argparse.Namespace):
    """Command line arguments that are expected in calls to the quickopds function.

    Arguments:
        directory: path to local directory containing ebooks (default current directory)
        url: url where the feed will be hosted (default https://example.com/ebooks)
        title: title for the feed (default 'My ebook catalog')
        author: named owner of the feed (default 'quickopds')
    """

    directory: Path
    url: str
    title: str
    author: str


def main() -> None:
    """Run the quickopds program.

    This function is the main entry point to quickopds. It parses command-line arguments
    and outputs a complete OPDS feed file and style file to that directory.
    """
    # Handle arguments
    parser = argparse.ArgumentParser(
        prog="quickopds",
        description="Statically generate an opds ebook feed for a directory",
    )
    parser.add_argument(
        "directory",
        default=".",
        help="path to local directory containing ebooks (default current directory)",
        nargs="?",
        type=Path,
    )
    parser.add_argument(
        "--url",
        default="https://example.com/ebooks",
        help="url where the feed will be hosted (default https://example.com/ebooks)",
        type=str,
    )
    parser.add_argument(
        "--title",
        default="My ebook catalog",
        help="title for the feed (default 'My ebook catalog')",
        type=str,
    )
    parser.add_argument(
        "--author",
        default="quickopds",
        help="named owner of the feed (default 'quickopds')",
        type=str,
    )
    args = parser.parse_args(namespace=CliArgs())

    # Normalise paths
    directory_path = args.directory
    directory_url = force_trailing_slash(args.url)
    feed_title = args.title
    feed_author = args.author

    # Compute path to feed file
    feed_path = directory_path.joinpath(FEED_FILENAME)

    # Create feed file
    tree_dict = make_tree(Path(directory_path), directory_url, feed_title, feed_author)
    generate_xml(tree_dict, feed_path)

    # Copy xsl style file
    style_file = importlib.resources.files("quickopds").joinpath(STYLE_FILENAME)
    copy_file(style_file, directory_path.joinpath(STYLE_FILENAME))


if __name__ == "__main__":
    main()
