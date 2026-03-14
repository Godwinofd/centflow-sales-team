"""
Lead Scraper — finds real companies from public sources.

Sources:
  1. Google Search (scrapes SERPs for business listings)
  2. Bing Search (backup)
  3. Companies House API (UK company registry — free, no key)
  4. Apollo.io people search (if API key provided)

All results are normalized into the same ProspectData format.
"""
import asyncio
import re
import random
import json
from dataclasses import dataclass, field
from typing import List, Optional
from urllib.parse import quote_plus, urljoin

import httpx
from bs4 import BeautifulSoup

from config.settings import settings
from core.logger import get_logger
from core.guardrails import normalize_domain, normalize_email

logger = get_logger("scraper")

# Rotate user agents to avoid blocks
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:123.0) Gecko/20100101 Firefox/123.0",
]


@dataclass
class ProspectData:
    """Normalized prospect data from any source."""
    company_name: str
    domain: str = ""
    website_url: str = ""
    industry: str = ""
    location: str = ""
    country: str = "UK"
    employee_count: str = ""
    revenue_estimate: str = ""
    description: str = ""
    linkedin_url: str = ""

    contact_first_name: str = ""
    contact_last_name: str = ""
    contact_title: str = ""
    contact_email: str = ""
    contact_linkedin: str = ""

    source: str = "scraper"
    confidence: float = 0.0
    raw_data: dict = field(default_factory=dict)

    @property
    def full_contact_name(self):
        return f"{self.contact_first_name} {self.contact_last_name}".strip()


# ─────────────────────────────────────────────────────────────────
# COMPANIES HOUSE (UK company registry — free API)
# ─────────────────────────────────────────────────────────────────
class CompaniesHouseClient:
    BASE_URL = "https://api.company-information.service.gov.uk"

    def __init__(self):
        self.api_key = getattr(settings, "COMPANIES_HOUSE_API_KEY", "")
        self.client = httpx.AsyncClient(timeout=15)

    async def search_companies(self, query: str, industry_hint: str = "",
                                items_per_page: int = 20) -> List[ProspectData]:
        """
        Search UK Companies House for companies matching a query.
        Returns basic company info — no contact data.
        """
        try:
            params = {"q": query, "items_per_page": items_per_page}
            headers = {}
            if self.api_key:
                import base64
                auth = base64.b64encode(f"{self.api_key}:".encode()).decode()
                headers["Authorization"] = f"Basic {auth}"

            resp = await self.client.get(
                f"{self.BASE_URL}/search/companies",
                params=params,
                headers=headers
            )
            if resp.status_code != 200:
                logger.warning(f"Companies House search failed: {resp.status_code}")
                return []

            data = resp.json()
            results = []
            for item in data.get("items", []):
                address = item.get("address", {})
                location = ", ".join(filter(None, [
                    address.get("locality"),
                    address.get("region"),
                    address.get("country")
                ]))
                prospect = ProspectData(
                    company_name=item.get("title", ""),
                    location=location or "UK",
                    country="UK",
                    description=item.get("description", ""),
                    source="companies_house",
                    confidence=0.6,
                    raw_data=item
                )
                results.append(prospect)

            await asyncio.sleep(settings.SCRAPE_DELAY_SECONDS)
            return results

        except Exception as e:
            logger.error(f"Companies House search error: {e}")
            return []

    async def get_company_details(self, company_number: str) -> dict:
        try:
            resp = await self.client.get(f"{self.BASE_URL}/company/{company_number}")
            if resp.status_code == 200:
                return resp.json()
        except Exception as e:
            logger.error(f"Companies House detail error: {e}")
        return {}


# ─────────────────────────────────────────────────────────────────
# WEB SCRAPER — finds company websites from search engines
# ─────────────────────────────────────────────────────────────────
class WebScraper:

    def __init__(self):
        self.client = httpx.AsyncClient(
            timeout=15,
            follow_redirects=True,
            headers={"Accept-Language": "en-GB,en;q=0.9"}
        )

    def _random_ua(self) -> dict:
        return {"User-Agent": random.choice(USER_AGENTS)}

    async def scrape_website_info(self, url: str) -> dict:
        """
        Fetch a company website and extract:
        - Title, meta description
        - Company name signals
        - Contact page info
        - Any email addresses mentioned
        - Social media links
        """
        try:
            resp = await self.client.get(url, headers=self._random_ua())
            if resp.status_code != 200:
                return {}

            soup = BeautifulSoup(resp.text, "lxml")

            # Basic meta
            title = soup.find("title")
            description = (
                soup.find("meta", attrs={"name": "description"}) or
                soup.find("meta", attrs={"property": "og:description"})
            )
            og_title = soup.find("meta", attrs={"property": "og:title"})

            # Find emails in page
            email_pattern = re.compile(r'[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}')
            page_text = soup.get_text()
            emails_found = list(set(email_pattern.findall(page_text)))
            # Filter out common non-contact emails
            emails_found = [e for e in emails_found
                           if not any(x in e.lower() for x in
                                     ["noreply", "support@", "info@wordpress", "schema.org"])]

            # Social links
            social = {}
            for link in soup.find_all("a", href=True):
                href = link["href"].lower()
                if "linkedin.com/company" in href:
                    social["linkedin"] = link["href"]
                elif "twitter.com" in href or "x.com" in href:
                    social["twitter"] = link["href"]

            # Phone numbers
            phone_pattern = re.compile(r'(?:\+44|0)[\s\-]?(?:\d[\s\-]?){9,10}')
            phones = phone_pattern.findall(page_text)

            await asyncio.sleep(0.5)
            return {
                "title": title.text.strip() if title else "",
                "meta_description": description.get("content", "") if description else "",
                "og_title": og_title.get("content", "") if og_title else "",
                "emails_found": emails_found[:5],
                "social_links": social,
                "phones": list(set(phones))[:3],
                "page_length": len(page_text),
            }

        except Exception as e:
            logger.debug(f"Website scrape error for {url}: {e}")
            return {}

    async def find_contact_page(self, base_url: str) -> dict:
        """Try to find the contact/about page and extract more info."""
        contact_paths = ["/contact", "/about", "/contact-us", "/about-us", "/team"]
        for path in contact_paths:
            try:
                url = base_url.rstrip("/") + path
                resp = await self.client.get(url, headers=self._random_ua())
                if resp.status_code == 200:
                    soup = BeautifulSoup(resp.text, "lxml")
                    text = soup.get_text()
                    email_pattern = re.compile(r'[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}')
                    emails = email_pattern.findall(text)
                    if emails:
                        return {"contact_page": url, "emails": list(set(emails))[:3]}
                await asyncio.sleep(0.3)
            except Exception:
                continue
        return {}

    async def search_bing(self, query: str, num_results: int = 10) -> List[dict]:
        """
        Scrape Bing search results — more scraper-friendly than Google.
        """
        try:
            search_url = f"https://www.bing.com/search?q={quote_plus(query)}&count={num_results}&setlang=en-GB&cc=GB"
            resp = await self.client.get(search_url, headers={
                **self._random_ua(),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-GB,en;q=0.9",
            })
            await asyncio.sleep(settings.SCRAPE_DELAY_SECONDS)

            if resp.status_code != 200:
                logger.warning(f"Bing search returned {resp.status_code}")
                return []

            soup = BeautifulSoup(resp.text, "lxml")
            results = []

            # Bing organic results are in <li class="b_algo">
            for item in soup.select("li.b_algo"):
                title_el = item.select_one("h2 a")
                snippet_el = item.select_one(".b_caption p")
                if not title_el:
                    continue
                href = title_el.get("href", "")
                if not href.startswith("http"):
                    continue
                domain = normalize_domain(href)
                if not domain:
                    continue
                results.append({
                    "title": title_el.get_text(strip=True),
                    "url": href,
                    "snippet": snippet_el.get_text(strip=True) if snippet_el else "",
                    "domain": domain,
                })
                if len(results) >= num_results:
                    break

            logger.debug(f"Bing '{query[:50]}' → {len(results)} results")
            return results

        except Exception as e:
            logger.error(f"Bing search error: {e}")
            return []

    async def search_duckduckgo(self, query: str, num_results: int = 10) -> List[dict]:
        """Alias to Bing (more reliable than DDG for scraping)."""
        return await self.search_bing(query, num_results)

    async def search_google(self, query: str, num_results: int = 10) -> List[dict]:
        """Try DuckDuckGo first, fall back to Google if it fails."""
        results = await self.search_duckduckgo(query, num_results)
        if results:
            return results
        # Google fallback
        try:
            search_url = f"https://www.google.com/search?q={quote_plus(query)}&num={num_results}&hl=en"
            resp = await self.client.get(search_url, headers={
                **self._random_ua(),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
            })
            await asyncio.sleep(settings.SCRAPE_DELAY_SECONDS)
            if resp.status_code != 200:
                return []
            soup = BeautifulSoup(resp.text, "lxml")
            google_results = []
            for a in soup.select("a[href]"):
                href = a.get("href", "")
                if href.startswith("/url?q="):
                    href = href[7:].split("&")[0]
                if not href.startswith("http"):
                    continue
                domain = normalize_domain(href)
                if not domain or domain in ["google.com", "youtube.com", "facebook.com"]:
                    continue
                h3 = a.find("h3")
                if h3:
                    google_results.append({
                        "title": h3.get_text(strip=True),
                        "url": href,
                        "snippet": "",
                        "domain": domain,
                    })
                if len(google_results) >= num_results:
                    break
            return google_results
        except Exception as e:
            logger.error(f"Google fallback search error: {e}")
            return []


# ─────────────────────────────────────────────────────────────────
# APOLLO.IO CLIENT
# ─────────────────────────────────────────────────────────────────
class ApolloClient:
    BASE_URL = "https://api.apollo.io/v1"

    def __init__(self):
        self.api_key = settings.APOLLO_API_KEY
        self.client = httpx.AsyncClient(
            timeout=30,
            headers={"X-Api-Key": settings.APOLLO_API_KEY, "Content-Type": "application/json"}
        )

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    async def search_people(self, titles: List[str], industries: List[str],
                             locations: List[str], per_page: int = 25) -> List[ProspectData]:
        """Search Apollo for people matching criteria."""
        if not self.available:
            logger.info("Apollo API not configured — skipping")
            return []

        try:
            payload = {
                "person_titles": titles,
                "organization_industry_tag_ids": [],
                "person_locations": locations,
                "per_page": per_page,
                "page": 1,
            }
            if industries:
                payload["q_organization_keyword_tags"] = industries

            # Try people/search (works on free plan)
            resp = await self.client.post(
                f"{self.BASE_URL}/people/search",
                json=payload
            )
            await asyncio.sleep(settings.SCRAPE_DELAY_SECONDS)

            if resp.status_code == 403:
                # Free plan — people search not available, Apollo will be used for enrichment only
                logger.info("Apollo free plan — people search not available, using for enrichment only")
                return []
            if resp.status_code != 200:
                logger.warning(f"Apollo search failed: {resp.status_code} — {resp.text[:200]}")
                return []

            data = resp.json()
            results = []

            for person in data.get("people", []):
                org = person.get("organization", {}) or {}
                prospect = ProspectData(
                    company_name=org.get("name", ""),
                    domain=normalize_domain(org.get("website_url", "")),
                    website_url=org.get("website_url", ""),
                    industry=org.get("industry", ""),
                    employee_count=str(org.get("estimated_num_employees", "")),
                    location=f"{person.get('city', '')}, {person.get('country', '')}".strip(", "),
                    country=person.get("country", ""),
                    linkedin_url=org.get("linkedin_url", ""),
                    contact_first_name=person.get("first_name", ""),
                    contact_last_name=person.get("last_name", ""),
                    contact_title=person.get("title", ""),
                    contact_email=person.get("email", ""),
                    contact_linkedin=person.get("linkedin_url", ""),
                    source="apollo",
                    confidence=0.9,
                    raw_data=person
                )
                results.append(prospect)

            return results

        except Exception as e:
            logger.error(f"Apollo search error: {e}")
            return []

    async def enrich_person(self, email: str = "", linkedin_url: str = "") -> Optional[dict]:
        """Enrich a single person by email or LinkedIn URL."""
        if not self.available or (not email and not linkedin_url):
            return None

        try:
            payload = {}
            if email:
                payload["email"] = email
            if linkedin_url:
                payload["linkedin_url"] = linkedin_url

            resp = await self.client.post(f"{self.BASE_URL}/people/match", json=payload)
            await asyncio.sleep(1)

            if resp.status_code == 200:
                return resp.json().get("person")
        except Exception as e:
            logger.error(f"Apollo enrich error: {e}")
        return None


# ─────────────────────────────────────────────────────────────────
# HUNTER.IO CLIENT
# ─────────────────────────────────────────────────────────────────
class HunterClient:
    BASE_URL = "https://api.hunter.io/v2"

    def __init__(self):
        self.api_key = settings.HUNTER_API_KEY
        self.client = httpx.AsyncClient(timeout=15)

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    async def find_email(self, first_name: str, last_name: str, domain: str) -> Optional[dict]:
        """Find a professional email address for a person at a company."""
        if not self.available:
            return None

        try:
            resp = await self.client.get(f"{self.BASE_URL}/email-finder", params={
                "domain": domain,
                "first_name": first_name,
                "last_name": last_name,
                "api_key": self.api_key
            })
            await asyncio.sleep(0.5)

            if resp.status_code == 200:
                data = resp.json().get("data", {})
                if data.get("email"):
                    return {
                        "email": data["email"],
                        "confidence": data.get("score", 0),
                        "sources": data.get("sources", [])
                    }
        except Exception as e:
            logger.error(f"Hunter email find error: {e}")
        return None

    async def verify_email(self, email: str) -> dict:
        """Verify if an email address is valid."""
        if not self.available:
            return {"valid": None, "reason": "hunter_not_configured"}

        try:
            resp = await self.client.get(f"{self.BASE_URL}/email-verifier", params={
                "email": email,
                "api_key": self.api_key
            })
            if resp.status_code == 200:
                data = resp.json().get("data", {})
                return {
                    "valid": data.get("result") in ["deliverable"],
                    "status": data.get("result"),
                    "reason": data.get("reason", ""),
                    "disposable": data.get("disposable", False),
                    "accept_all": data.get("accept_all", False),
                }
        except Exception as e:
            logger.error(f"Hunter verify error: {e}")
        return {"valid": None, "reason": "verification_failed"}

    async def domain_search(self, domain: str, department: str = None) -> List[dict]:
        """Find all emails at a domain."""
        if not self.available:
            return []

        try:
            params = {"domain": domain, "api_key": self.api_key, "limit": 10}
            if department:
                params["department"] = department

            resp = await self.client.get(f"{self.BASE_URL}/domain-search", params=params)
            if resp.status_code == 200:
                data = resp.json().get("data", {})
                return data.get("emails", [])
        except Exception as e:
            logger.error(f"Hunter domain search error: {e}")
        return []


# ─────────────────────────────────────────────────────────────────
# OPENSTREETMAP / OVERPASS API  (free, no key, real UK/IE businesses)
# ─────────────────────────────────────────────────────────────────
class OSMClient:
    """
    Uses OpenStreetMap Overpass API to find real local businesses.
    Free, no API key, global coverage. Returns name, address, website, phone.
    """
    OVERPASS_URL = "https://overpass-api.de/api/interpreter"

    # Map industry keywords → OSM amenity/shop/office tags
    INDUSTRY_TAGS = {
        "dental":       [("amenity", "dentist")],
        "dentist":      [("amenity", "dentist")],
        "legal":        [("amenity", "lawyers"), ("office", "lawyer"), ("office", "solicitor")],
        "solicitor":    [("amenity", "lawyers"), ("office", "lawyer"), ("office", "solicitor")],
        "solicitors":   [("amenity", "lawyers"), ("office", "lawyer"), ("office", "solicitor")],
        "law firm":     [("amenity", "lawyers"), ("office", "lawyer")],
        "accountant":   [("office", "accountant")],
        "accountancy":  [("office", "accountant")],
        "recruitment":  [("office", "employment_agency")],
        "estate agent": [("office", "estate_agent")],
        "estate agents":[("office", "estate_agent")],
        "gym":          [("leisure", "fitness_centre"), ("leisure", "sports_centre")],
        "fitness":      [("leisure", "fitness_centre")],
        "physiotherapy":[("amenity", "physiotherapist"), ("healthcare", "physiotherapist")],
        "optician":     [("amenity", "optician")],
        "veterinary":   [("amenity", "veterinary")],
        "pharmacy":     [("amenity", "pharmacy")],
        "financial":    [("office", "financial")],
        "insurance":    [("office", "insurance")],
        "architect":    [("office", "architect")],
        "construction": [("office", "construction")],
    }

    # Map location names → OSM area names
    # Longer/compound keys should come first in lookups (sorted by length desc)
    AREA_MAP = {
        "northern ireland": "Northern Ireland",
        "united kingdom": "United Kingdom",
        "dublin, ireland": "Dublin",
        "manchester": "Manchester",
        "birmingham": "Birmingham",
        "edinburgh": "Edinburgh",
        "liverpool": "Liverpool",
        "glasgow": "Glasgow",
        "bristol": "Bristol",
        "cardiff": "Cardiff",
        "belfast": "Belfast",
        "ireland": "Ireland",
        "england": "England",
        "scotland": "Scotland",
        "london": "London",
        "dublin": "Dublin",
        "wales": "Wales",
        "uk": "United Kingdom",
    }

    def __init__(self):
        self.client = httpx.AsyncClient(timeout=30)

    def _get_tags(self, industry: str) -> list:
        """Return OSM tag pairs for a given industry string."""
        industry_lower = industry.lower()
        for keyword, tags in self.INDUSTRY_TAGS.items():
            if keyword in industry_lower:
                return tags
        return []

    def _get_area(self, location: str) -> str:
        """
        Return OSM area name for a location string.
        Checks longer/more-specific keys first to avoid 'ireland' matching before 'dublin'.
        """
        loc_lower = location.lower()
        # Sort by key length descending so "northern ireland" > "ireland", "dublin" etc.
        for key in sorted(self.AREA_MAP, key=len, reverse=True):
            if key in loc_lower:
                return self.AREA_MAP[key]
        return "United Kingdom"

    async def search_businesses(self, industry: str, location: str,
                                 limit: int = 30) -> List[ProspectData]:
        tags = self._get_tags(industry)
        if not tags:
            logger.debug(f"OSM: no tag mapping for industry '{industry}'")
            return []

        area = self._get_area(location)
        results = []

        for tag_key, tag_val in tags:
            if len(results) >= limit:
                break
            query = f"""
[out:json][timeout:25];
area["name"="{area}"]->.a;
(
  node["{tag_key}"="{tag_val}"](area.a);
  way["{tag_key}"="{tag_val}"](area.a);
);
out body {limit};
"""
            try:
                resp = await self.client.post(
                    self.OVERPASS_URL,
                    data={"data": query},
                    headers={"Content-Type": "application/x-www-form-urlencoded"}
                )
                if resp.status_code != 200:
                    logger.warning(f"Overpass API returned {resp.status_code}")
                    continue

                data = resp.json()
                for element in data.get("elements", []):
                    tags_data = element.get("tags", {})
                    name = tags_data.get("name", "")
                    if not name:
                        continue

                    website = tags_data.get("website", "") or tags_data.get("url", "")
                    phone = tags_data.get("phone", "") or tags_data.get("contact:phone", "")
                    email = tags_data.get("email", "") or tags_data.get("contact:email", "")
                    addr_city = tags_data.get("addr:city", "") or tags_data.get("addr:town", "")
                    addr_country = tags_data.get("addr:country", "")
                    country = "Ireland" if addr_country in ("IE", "Ireland") else "UK"

                    domain = normalize_domain(website) if website else ""

                    prospect = ProspectData(
                        company_name=name,
                        domain=domain,
                        website_url=website,
                        industry=industry,
                        location=addr_city or location,
                        country=country,
                        contact_email=normalize_email(email) if email else "",
                        source="openstreetmap",
                        confidence=0.7,
                        raw_data={
                            "phone": phone,
                            "osm_id": element.get("id"),
                            "tags": tags_data,
                        }
                    )
                    results.append(prospect)

            except Exception as e:
                logger.error(f"Overpass query error: {e}")

        # Shuffle so we don't always return the same geographic cluster
        random.shuffle(results)
        logger.info(f"OSM found {len(results)} '{industry}' businesses in '{area}'")
        return results[:limit]


# ─────────────────────────────────────────────────────────────────
# COMBINED LEAD SOURCER
# ─────────────────────────────────────────────────────────────────
class LeadSourcer:
    """
    Combines all sources and returns the best prospects.
    Priority: Apollo (if keyed) → Google Search + Website Scrape → Companies House
    """

    def __init__(self):
        self.apollo = ApolloClient()
        self.hunter = HunterClient()
        self.scraper = WebScraper()
        self.companies_house = CompaniesHouseClient()
        self.osm = OSMClient()

    async def source_leads(self, campaign: dict) -> List[ProspectData]:
        """
        Source leads based on campaign criteria.
        Returns deduplicated list of ProspectData.
        """
        industry = campaign.get("target_industry", "e-commerce")
        location = campaign.get("target_location", "UK")
        target_count = campaign.get("leads_target", 10)
        service_focus = campaign.get("service_focus", "website_redesign")

        logger.info(f"Sourcing {target_count} leads | industry:{industry} | location:{location}")

        prospects = []

        # 1. Try Apollo first (highest quality — requires API key)
        if self.apollo.available:
            logger.info("Using Apollo.io for lead sourcing")
            apollo_results = await self.apollo.search_people(
                titles=["Managing Director", "CEO", "Founder", "Director", "Owner"],
                industries=[industry],
                locations=[location],
                per_page=min(target_count, 25)
            )
            prospects.extend(apollo_results)
            logger.info(f"Apollo returned {len(apollo_results)} prospects")

        # 2. OpenStreetMap — free, real businesses, no key needed
        if len(prospects) < target_count:
            logger.info("Using OpenStreetMap for real business data")
            osm_results = await self.osm.search_businesses(
                industry=industry,
                location=location,
                limit=min(target_count * 3, 60)   # over-fetch for dedup headroom
            )
            prospects.extend(osm_results)

        # 3. Companies House (UK-specific, free with API key)
        if len(prospects) < target_count and "UK" in location:
            logger.info("Using Companies House for UK companies")
            ch_results = await self.companies_house.search_companies(
                query=f"{industry} company",
                items_per_page=min(target_count - len(prospects), 20)
            )
            prospects.extend(ch_results)

        # Deduplicate by domain
        seen_domains = set()
        unique_prospects = []
        for p in prospects:
            domain_key = p.domain or p.company_name.lower()
            if domain_key not in seen_domains:
                seen_domains.add(domain_key)
                unique_prospects.append(p)

        # Domain enrichment pass: for prospects without a domain, try Clearbit lookup
        no_domain = [p for p in unique_prospects if not p.domain]
        if no_domain:
            logger.info(f"Finding domains for {len(no_domain)} businesses via Clearbit...")
            for p in no_domain:
                try:
                    domain = await self._find_domain_for_business(p.company_name, p.location)
                    if domain:
                        p.domain = domain
                        p.website_url = p.website_url or f"https://{domain}"
                except Exception:
                    pass

        logger.info(f"Sourced {len(unique_prospects)} unique prospects")
        return unique_prospects[:target_count]

    # Domains to skip — job boards, directories, large chains, aggregators, regulators
    _SKIP_DOMAINS = {
        "linkedin.com", "facebook.com", "twitter.com", "instagram.com",
        "indeed.com", "reed.co.uk", "totaljobs.com", "yell.com", "yelp.co.uk",
        "checkatrade.com", "trustpilot.com", "companies-house.co.uk",
        "gov.uk", "companieshouse.gov.uk", "wikipedia.org", "youtube.com",
        "glassdoor.co.uk", "glassdoor.com", "amazon.co.uk", "amazon.com",
        "google.com", "bing.com", "duckduckgo.com",
        # Legal directories & regulators
        "lawsociety.org.uk", "solicitors.lawsociety.org.uk", "sra.org.uk",
        "barcouncil.org.uk", "chambers.com", "legalservices.gov.uk",
        "legalbenchmark.com", "legal500.com", "lawgazette.co.uk",
        # Business directories
        "companies-house.service.gov.uk", "find-and-update.company-information.service.gov.uk",
        "companieshouse.com", "cylex.co.uk", "scoot.co.uk", "192.com",
        "freeindex.co.uk", "brownbook.net", "hotfrog.co.uk",
        # Irish directories & regulators
        "lawsociety.ie", "reviewsolicitors.ie", "legalaid.ie",
        "councils.ie", "hse.ie", "revenue.ie",
        # Medical/dental directories
        "nhs.uk", "cqc.org.uk", "gdc-uk.org", "bda.org",
        # Review & rating sites
        "reviews.co.uk", "review.co.uk", "feefo.com", "g2.com",
        # Recruitment/HR
        "hays.co.uk", "michaelpage.co.uk", "robertwalters.co.uk",
        "randstad.co.uk", "adecco.co.uk", "manpower.co.uk",
    }

    async def _source_from_google(self, industry: str, location: str, count: int) -> List[ProspectData]:
        """Build queries and scrape DuckDuckGo/Google for SMB companies."""
        # Queries tuned for finding SMB owner-managed businesses, not large chains
        city_hints = "Manchester OR Birmingham OR Leeds OR Bristol OR Edinburgh OR Dublin OR Cardiff OR Liverpool"
        queries = [
            f'{industry} site:co.uk OR site:ie -directory -register -find',
            f'{industry} ({city_hints}) "about us" -jobs -careers',
            f'local {industry} small business {location} "established"',
        ]

        all_prospects = []
        seen_domains = set()

        for query in queries:
            if len(all_prospects) >= count:
                break

            results = await self.scraper.search_google(query, num_results=10)
            for r in results:
                domain = r.get("domain", "")
                if not domain or domain in self._SKIP_DOMAINS or domain in seen_domains:
                    continue
                seen_domains.add(domain)

                # Use the homepage URL, not a subpage
                from urllib.parse import urlparse
                parsed = urlparse(r.get("url", ""))
                homepage = f"{parsed.scheme}://{parsed.netloc}"

                title = r.get("title", "")
                company_name = self._extract_company_name(title, domain)

                prospect = ProspectData(
                    company_name=company_name,
                    domain=domain,
                    website_url=homepage,
                    industry=industry,
                    location=location,
                    country="UK" if "uk" in location.lower() or ".co.uk" in domain else
                             "Ireland" if ".ie" in domain else "UK",
                    description=r.get("snippet", ""),
                    source="google_search",
                    confidence=0.5,
                )
                all_prospects.append(prospect)

            await asyncio.sleep(settings.SCRAPE_DELAY_SECONDS)

        return all_prospects

    def _extract_company_name(self, title: str, domain: str) -> str:
        """Extract company name from page title or domain."""
        import re
        # Strip leading navigation labels
        title = re.sub(
            r'^(Contact Us?|About Us?|Home|Welcome|Services?)\s*[-|:]\s*',
            '', title, flags=re.IGNORECASE
        )
        # Strip trailing noise
        for suffix in [
            " | Home", " - Home", " | Official", " | Welcome",
            " | Contact Us", " - Contact Us", " | About", " - About",
            " Ltd", " Limited", " LLP", " LTD", " PLC",
            " | Services", " - Services",
        ]:
            title = title.replace(suffix, "").replace(suffix.lower(), "")

        title = title.strip(" -|:")
        if title and 2 < len(title) < 60:
            return title

        # Fall back to domain
        name = domain.split('.')[0].replace('-', ' ').replace('_', ' ')
        return name.title()

    async def _find_domain_for_business(self, company_name: str, location: str) -> str:
        """
        Find a business's domain using Clearbit Autocomplete (free, no key).
        Falls back to Bing search if Clearbit returns nothing.
        """
        # Determine if we're looking for UK/IE businesses
        loc_lower = location.lower()
        prefer_uk = any(x in loc_lower for x in ["uk", "united kingdom", "england", "ireland", "scotland", "wales"])

        # Try Clearbit autocomplete first — free, no key, instant
        try:
            resp = await self.scraper.client.get(
                "https://autocomplete.clearbit.com/v1/companies/suggest",
                params={"query": company_name},
                headers={"User-Agent": "Mozilla/5.0"}
            )
            if resp.status_code == 200:
                companies = resp.json()
                uk_match = None
                first_match = None
                for co in companies[:5]:
                    domain = co.get("domain", "")
                    if not domain or domain in self._SKIP_DOMAINS:
                        continue
                    is_uk_domain = domain.endswith(".co.uk") or domain.endswith(".ie") or \
                                   domain.endswith(".org.uk") or domain.endswith(".me.uk")
                    if prefer_uk and is_uk_domain and uk_match is None:
                        uk_match = domain
                    elif first_match is None:
                        first_match = domain
                # Prefer UK domain; only use non-UK if explicitly asked or no UK found
                chosen = uk_match or (first_match if not prefer_uk else None)
                if chosen:
                    logger.debug(f"Clearbit domain for '{company_name}': {chosen}")
                    return chosen
        except Exception as e:
            logger.debug(f"Clearbit autocomplete error: {e}")

        # Fallback: Bing search
        query = f'"{company_name}" {location} official site'
        results = await self.scraper.search_bing(query, num_results=5)
        for r in results:
            domain = r.get("domain", "")
            if domain and domain not in self._SKIP_DOMAINS:
                logger.debug(f"Bing domain for '{company_name}': {domain}")
                return domain
        return ""

    async def enrich_prospect_email(self, prospect: ProspectData) -> ProspectData:
        """Try to find a contact and email for a prospect using Apollo + Hunter."""
        if prospect.contact_email:
            return prospect  # Already have email

        # Step 0: If no domain, try to find the business website via search
        if not prospect.domain and prospect.company_name:
            prospect.domain = await self._find_domain_for_business(
                prospect.company_name, prospect.location
            )
            if prospect.domain and not prospect.website_url:
                prospect.website_url = f"https://{prospect.domain}"
                logger.info(f"Found domain for {prospect.company_name}: {prospect.domain}")

        # Step 1: If no contact name yet, try Apollo domain lookup to find the owner/director
        if self.apollo.available and prospect.domain and not prospect.contact_first_name:
            try:
                person = await self.apollo.enrich_person(linkedin_url="") or {}
                # Apollo domain search via organization enrich
                resp = await self.apollo.client.post(
                    f"{self.apollo.BASE_URL}/organizations/enrich",
                    json={"domain": prospect.domain}
                )
                if resp.status_code == 200:
                    org = resp.json().get("organization", {}) or {}
                    # Try to get owner/director from the org's people
                    for person in org.get("current_employees", [])[:5]:
                        title = (person.get("title") or "").lower()
                        if any(t in title for t in ["owner", "director", "founder", "ceo", "managing", "principal", "partner"]):
                            prospect.contact_first_name = person.get("first_name", "")
                            prospect.contact_last_name = person.get("last_name", "")
                            prospect.contact_title = person.get("title", "")
                            if person.get("email"):
                                prospect.contact_email = person["email"]
                            logger.info(f"Apollo found contact: {prospect.full_contact_name} at {prospect.company_name}")
                            break
            except Exception as e:
                logger.debug(f"Apollo enrich error for {prospect.domain}: {e}")

        # Step 2: Use Hunter to find/verify email if we have a name
        if not prospect.contact_email and self.hunter.available:
            if prospect.contact_first_name and prospect.contact_last_name and prospect.domain:
                result = await self.hunter.find_email(
                    first_name=prospect.contact_first_name,
                    last_name=prospect.contact_last_name,
                    domain=prospect.domain
                )
                if result and result.get("confidence", 0) > 50:
                    prospect.contact_email = result["email"]
                    logger.info(f"Hunter found email: {prospect.contact_email} (conf:{result['confidence']}%)")
            elif prospect.domain:
                # Domain search — find any senior contact at the company
                emails = await self.hunter.domain_search(prospect.domain, department="management")
                if emails:
                    best = max(emails, key=lambda e: e.get("confidence", 0))
                    if best.get("confidence", 0) > 50:
                        prospect.contact_email = best["value"]
                        prospect.contact_first_name = prospect.contact_first_name or best.get("first_name", "")
                        prospect.contact_last_name = prospect.contact_last_name or best.get("last_name", "")
                        prospect.contact_title = prospect.contact_title or best.get("position", "")
                        logger.info(f"Hunter domain search found: {prospect.contact_email} at {prospect.domain}")

        return prospect

    async def verify_email(self, email: str) -> bool:
        """Verify an email address."""
        if not self.hunter.available:
            return True  # Assume valid if can't verify
        result = await self.hunter.verify_email(email)
        return result.get("valid", True) is not False
