import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, UTC
from urllib.parse import quote

def timestamp(time: datetime) -> str:
    return time.isoformat().replace("+00:00", "Z")

@dataclass
class Link:
    href: str
    attributes: dict[str, str]

    def to_xml_element(self) -> ET.Element:
        element = ET.Element("link", {"href": self.href} | self.attributes)
        return element


class Entry:
    entry_id: str
    updated: datetime
    title: str
    author_names: list[str]
    content: str
    links: list[Link]

    def __init__(self, url: str, stem: str) -> None:
        self.entry_id = url + quote(stem)
        self.updated = datetime.fromtimestamp(0, UTC)
        self.title = stem
        self.author_names = ["Unknown"]
        self.content = ""
        self.links = []

    def to_xml_element(self) -> ET.Element:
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
    feed_id: str
    updated: datetime
    title: str
    author_names: list[str]
    url: str
    entries: list[Entry]
    #NAME: "{http://www.w3.org/2005/Atom}feed",
    #{NAME: "link", "rel": "self", "type": "application/atom+xml", "href": url},

    def to_xml_element(self) -> ET.Element:
        element = ET.Element("{http://www.w3.org/2005/Atom}feed")
        ET.SubElement(element, "title").text = self.title
        ET.SubElement(element, "id").text = self.feed_id
        ET.SubElement(element, "updated").text = timestamp(self.updated)
        for name in self.author_names:
            ET.SubElement(ET.SubElement(element, "author"), "name").text = name
        ET.SubElement(element, "link", attrib={"rel": "self", "type": "application/atom+xml", "href": self.url})
        for entry in self.entries:
            element.append(entry.to_xml_element())
        return element
