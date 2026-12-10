"""Typed models for people.utwente.nl facts (web-sources plan 3.2)."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PersonOrg:
    """One organisational link from a profile page."""

    name: str
    abbr: str | None

    def to_dict(self) -> dict[str, str | None]:
        return {"name": self.name, "abbr": self.abbr}


@dataclass(frozen=True)
class PersonTile:
    """One SearchPersons result tile."""

    name: str
    slug: str
    url: str
    photo_url: str | None
    org_abbrs: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "slug": self.slug,
            "url": self.url,
            "photo_url": self.photo_url,
            "org_abbrs": list(self.org_abbrs),
        }


@dataclass(frozen=True)
class PersonProfile:
    """One parsed profile page."""

    slug: str
    canonical_name: str | None
    email: str | None
    orgs: tuple[PersonOrg, ...]
    faculty_abbr: str | None
    portal_person_url: str | None
    photo_url: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "canonical_name": self.canonical_name,
            "email": self.email,
            "orgs": [org.to_dict() for org in self.orgs],
            "faculty_abbr": self.faculty_abbr,
            "portal_person_url": self.portal_person_url,
            "photo_url": self.photo_url,
        }
