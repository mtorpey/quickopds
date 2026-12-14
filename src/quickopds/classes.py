"""Contains classes representing object types in the final OPDS XML document.

Assembling data into objects of these three classes allows us to establish the structure
of the XML document. A single Feed object is the root; it contains several Entries; and
each Entry contains one or more Links.

Each object has a `to_xml_element` method that can be called to assemble the actual XML
as an Element from Python's ElementTree module.

"""

import datetime as dt
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass


def timestamp(time: dt.datetime) -> str:
    """Render the given datetime in the format used for the OPDS feed.

    The format is ISO-8601, but with Z for the timezone.
    """
    return time.isoformat().replace("+00:00", "Z")


@dataclass
class Link:
    """Reference a single file in the OPDS feed.

    This might be an ebook or an image.

    Args:
        href: The URL where the file is being served.
        attributes: Metadata for this file, which may include format and mimetype.
    """

    href: str
    attributes: dict[str, str]

    def to_xml_element(self) -> ET.Element:
        """Return this link as an XML element."""
        return ET.Element("link", {"href": self.href} | self.attributes)


class Entry:
    """Reference a single entry in the OPDS feed.

    This will refer to a single book, which may be offered in several different formats
    represented by multiple links.

    Some books might have more metadata available than others. Objects of this class are
    created with most metadata missing, and reasonable default values are chosen. The
    fields should then be modified after creation if metadata is available.

    Args:
        entry_id: Unique ID for this book.
        updated: Latest time this entry or any its linked files was changed.
        title: Title of the book.
        author_names: Names of all authors of the book.
        content: A description of what the book is, perhaps a blurb.
        links: Links associated with this book, including ebook files and images.
    """

    entry_id: str
    updated: dt.datetime
    title: str
    author_names: list[str]
    content: str
    links: list[Link]

    def __init__(self, base_url: str, stem: str) -> None:
        """Create an entry, populating most fields with basic default values.

        Args:
            base_url: URL for the directory of this feed.
            stem: Unique filename prefix shared by all files for this book.
        """
        self.entry_id = base_url + urllib.parse.quote(stem)
        self.updated = dt.datetime.fromtimestamp(0, dt.UTC)
        self.title = stem
        self.author_names = ["Unknown"]
        self.content = ""
        self.links = []

    def to_xml_element(self) -> ET.Element:
        """Return this entry as an XML element."""
        element = ET.Element("entry")
        ET.SubElement(element, "id").text = self.entry_id
        ET.SubElement(element, "updated").text = timestamp(self.updated)
        ET.SubElement(element, "title").text = self.title
        for name in self.author_names:
            ET.SubElement(ET.SubElement(element, "author"), "name").text = name
        ET.SubElement(element, "content", attrib={"type": "text"}).text = self.content
        for link in self.links:
            element.append(link.to_xml_element())
        return element


@dataclass(kw_only=True)
class Feed:
    """Structure for the entire OPDS feed being created.

    This will determine almost the entire content of the final XML document.

    Args:
        feed_id: The URL at which this feed document will be served.
        updated: Latest time this document was updated.
        title: Title of the feed, shown as the header of the rendered HTML page.
        author_names: Names of the creators or maintainers of this feed, not the authors
          of any of its books.
        base_url: URL for the directory of this feed. Should be the parent of feed_id.
        entries: All entries contained in the feed.
    """

    feed_id: str
    updated: dt.datetime
    title: str
    author_names: list[str]
    base_url: str
    entries: list[Entry]

    def to_xml_element(self) -> ET.Element:
        """Return this entry as an XML element."""
        element = ET.Element("{http://www.w3.org/2005/Atom}feed")
        ET.SubElement(element, "title").text = self.title
        ET.SubElement(element, "id").text = self.feed_id
        ET.SubElement(element, "updated").text = timestamp(self.updated)
        for name in self.author_names:
            ET.SubElement(ET.SubElement(element, "author"), "name").text = name
        ET.SubElement(
            element,
            "link",
            attrib={
                "rel": "self",
                "type": "application/atom+xml",
                "href": self.base_url,
            },
        )
        for entry in self.entries:
            element.append(entry.to_xml_element())
        return element
