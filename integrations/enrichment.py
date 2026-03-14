"""
Enrichment Engine — builds a complete picture of each prospect.

Real integrations:
  - Google PageSpeed API (website performance — free)
  - Clearbit Enrichment API (company + person data)
  - Website scraping (tech stack, content analysis)
  - SEMrush/Ahrefs API (SEO traffic — optional)

All integrate into a single EnrichmentResult object.
"""
import asyncio
import re
import json
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from config.settings import settings
from core.logger import get_logger

logger = get_logger("enrichment")


@dataclass
class EnrichmentResult:
    """Complete enrichment data for a lead."""
    # Company basics
    company_name: str = ""
    industry: str = ""
    employee_count: str = ""
    revenue_estimate: str = ""
    founding_year: Optional[int] = None
    description: str = ""
    country: str = ""
    location: str = ""

    # Website analysis
    website_live: bool = False
    website_title: str = ""
    website_description: str = ""
    website_age_estimate: str = ""
    website_platform: str = ""    # WordPress, Shopify, etc.
    has_ecommerce: bool = False
    has_blog: bool = False
    has_ssl: bool = False
    mobile_friendly: bool = False

    # Performance
    pagespeed_mobile: Optional[int] = None
    pagespeed_desktop: Optional[int] = None
    lcp_seconds: Optional[float] = None       # Largest Contentful Paint
    cls_score: Optional[float] = None         # Cumulative Layout Shift
    fcp_seconds: Optional[float] = None       # First Contentful Paint
    performance_grade: str = ""               # A/B/C/D/F

    # SEO
    seo_traffic_estimate: Optional[int] = None
    domain_authority: Optional[int] = None
    backlinks_estimate: Optional[int] = None
    has_google_analytics: bool = False
    has_structured_data: bool = False
    meta_description_present: bool = False

    # Tech stack
    tech_stack: List[str] = field(default_factory=list)
    cms: str = ""                             # WordPress/Shopify/Squarespace/Custom/None
    analytics_tools: List[str] = field(default_factory=list)
    marketing_tools: List[str] = field(default_factory=list)
    ecommerce_platform: str = ""

    # Pain signal tags
    pain_point_tags: List[str] = field(default_factory=list)
    buying_signal_tags: List[str] = field(default_factory=list)

    # Contact data
    emails_found: List[str] = field(default_factory=list)
    phones_found: List[str] = field(default_factory=list)
    social_links: Dict[str, str] = field(default_factory=dict)

    # Enrichment meta
    completeness_score: int = 0
    data_sources: List[str] = field(default_factory=list)
    notes: str = ""

    def compute_tags(self):
        """Derive pain point and buying signal tags from the enrichment data."""
        pain = []
        buying = []

        # Website pain signals
        if not self.website_live:
            pain.append("no_website")
        if self.pagespeed_mobile and self.pagespeed_mobile < 50:
            pain.append("bad_performance")
        if self.pagespeed_mobile and self.pagespeed_mobile < 30:
            pain.append("critically_slow_website")
        if not self.has_ssl:
            pain.append("no_ssl")
        if not self.mobile_friendly:
            pain.append("not_mobile_friendly")
        if not self.meta_description_present:
            pain.append("poor_seo_basics")
        if not self.has_google_analytics:
            pain.append("no_analytics")
        if not self.has_ecommerce and self.industry and any(
            x in self.industry.lower() for x in ["retail", "e-commerce", "shop", "store"]
        ):
            pain.append("ecommerce_opportunity")
        if not self.has_ecommerce:
            pain.append("no_ecommerce")
        if self.cms in ["Squarespace", "Wix", "Weebly", ""]:
            pain.append("DIY_website_builder")
        if self.website_platform == "old_custom":
            pain.append("outdated_custom_site")
        if self.seo_traffic_estimate is not None and self.seo_traffic_estimate < 500:
            pain.append("low_seo_traffic")
        if not self.has_blog:
            pain.append("no_content_strategy")
        if self.lcp_seconds and self.lcp_seconds > 4.0:
            pain.append("poor_core_web_vitals")
        if self.cls_score and self.cls_score > 0.25:
            pain.append("layout_instability")

        # Buying signals
        if self.has_ecommerce:
            buying.append("has_ecommerce")
        if self.domain_authority and self.domain_authority > 20:
            buying.append("established_web_presence")
        if self.employee_count:
            try:
                count_str = re.sub(r'[^\d\-]', '', self.employee_count)
                parts = count_str.split('-')
                max_emp = int(parts[-1]) if parts[-1] else 0
                if 10 <= max_emp <= 500:
                    buying.append("right_size_company")
            except Exception:
                pass

        self.pain_point_tags = list(set(pain))
        self.buying_signal_tags = list(set(buying))

    def compute_completeness(self) -> int:
        """Score how complete the enrichment is (0–100)."""
        checks = [
            bool(self.company_name),
            bool(self.industry),
            bool(self.employee_count),
            bool(self.website_live),
            self.pagespeed_mobile is not None,
            bool(self.tech_stack),
            bool(self.pain_point_tags),
            bool(self.emails_found),
            bool(self.location),
            bool(self.description),
        ]
        self.completeness_score = int(sum(checks) / len(checks) * 100)
        return self.completeness_score

    def to_performance_grade(self) -> str:
        score = self.pagespeed_mobile or 0
        if score >= 90:
            return "A"
        elif score >= 70:
            return "B"
        elif score >= 50:
            return "C"
        elif score >= 30:
            return "D"
        else:
            return "F"


# ─────────────────────────────────────────────────────────────────
# GOOGLE PAGESPEED
# ─────────────────────────────────────────────────────────────────
class PageSpeedClient:
    API_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"

    def __init__(self):
        self.api_key = settings.PAGESPEED_API_KEY
        self.client = httpx.AsyncClient(timeout=30)

    async def analyze(self, url: str) -> Dict[str, Any]:
        """Run PageSpeed analysis on a URL. Returns mobile + desktop scores."""
        results = {}
        for strategy in ["mobile", "desktop"]:
            try:
                params = {"url": url, "strategy": strategy, "category": "performance"}
                if self.api_key:
                    params["key"] = self.api_key

                resp = await self.client.get(self.API_URL, params=params)
                await asyncio.sleep(1)

                if resp.status_code != 200:
                    logger.debug(f"PageSpeed {strategy} failed: {resp.status_code}")
                    continue

                data = resp.json()
                categories = data.get("lighthouseResult", {}).get("categories", {})
                audits = data.get("lighthouseResult", {}).get("audits", {})

                perf_score = int(categories.get("performance", {}).get("score", 0) * 100)

                # Core Web Vitals
                lcp = audits.get("largest-contentful-paint", {}).get("numericValue", 0) / 1000
                cls = audits.get("cumulative-layout-shift", {}).get("numericValue", 0)
                fcp = audits.get("first-contentful-paint", {}).get("numericValue", 0) / 1000

                results[strategy] = {
                    "score": perf_score,
                    "lcp": round(lcp, 2),
                    "cls": round(cls, 3),
                    "fcp": round(fcp, 2),
                }

            except Exception as e:
                logger.debug(f"PageSpeed error for {url}: {e}")

        return results


# ─────────────────────────────────────────────────────────────────
# WEBSITE ANALYZER
# ─────────────────────────────────────────────────────────────────
class WebsiteAnalyzer:
    """Analyze a website to detect CMS, tech stack, and digital health signals."""

    # Fingerprints for tech detection
    CMS_FINGERPRINTS = {
        "WordPress": [
            "/wp-content/", "/wp-includes/", "wp-json", "wordpress",
            'generator" content="WordPress'
        ],
        "Shopify": [
            "cdn.shopify.com", "myshopify.com", "Shopify.theme",
            'content="Shopify"'
        ],
        "Squarespace": [
            "squarespace.com", "static.squarespace.com",
            "squarespace-cdn.com"
        ],
        "Wix": [
            "wix.com", "wixstatic.com", "wixsite.com"
        ],
        "Webflow": [
            "webflow.com", "webflow.io"
        ],
        "Magento": [
            "mage/", "Magento", "magento"
        ],
        "WooCommerce": [
            "woocommerce", "wc-api", "/wc/"
        ],
        "BigCommerce": [
            "bigcommerce.com", "bigcommerceapis.com"
        ],
        "HubSpot": [
            "hs-scripts.com", "hubspot.com/", "hscta"
        ],
    }

    ANALYTICS_FINGERPRINTS = {
        "Google Analytics 4": ["gtag(", "G-", "googletagmanager"],
        "Universal Analytics": ["UA-", "ga('"],
        "Hotjar": ["hotjar.com"],
        "Mixpanel": ["mixpanel.com"],
        "Segment": ["segment.io", "segment.com/analytics"],
        "Facebook Pixel": ["fbq(", "facebook.net/en_US/fbevents"],
    }

    ECOMMERCE_SIGNALS = [
        "add to cart", "add to basket", "buy now", "checkout",
        "shopping cart", "/cart", "/basket", "/shop", "/product",
        "price", "£", "$", "in stock", "out of stock"
    ]

    def __init__(self):
        self.client = httpx.AsyncClient(
            timeout=20,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1)"}
        )

    async def analyze(self, url: str) -> EnrichmentResult:
        result = EnrichmentResult()

        if not url.startswith("http"):
            url = f"https://{url}"

        try:
            resp = await self.client.get(url)
            result.website_live = resp.status_code == 200
            result.has_ssl = url.startswith("https://") or str(resp.url).startswith("https://")

            if not result.website_live:
                result.notes = f"Website returned {resp.status_code}"
                return result

            html = resp.text
            soup = BeautifulSoup(html, "lxml")
            text_lower = html.lower()

            # Title & meta
            title_tag = soup.find("title")
            result.website_title = title_tag.text.strip()[:100] if title_tag else ""

            meta_desc = (soup.find("meta", attrs={"name": "description"}) or
                        soup.find("meta", attrs={"property": "og:description"}))
            if meta_desc:
                result.website_description = (meta_desc.get("content") or "")[:200]
                result.meta_description_present = bool(result.website_description)

            # CMS detection
            for cms, patterns in self.CMS_FINGERPRINTS.items():
                if any(p.lower() in text_lower for p in patterns):
                    result.cms = cms
                    result.website_platform = cms
                    result.tech_stack.append(cms)
                    break

            # Analytics detection
            for tool, patterns in self.ANALYTICS_FINGERPRINTS.items():
                if any(p in html for p in patterns):
                    result.analytics_tools.append(tool)
                    if "google" in tool.lower() or "gtag" in tool.lower():
                        result.has_google_analytics = True

            result.tech_stack.extend(result.analytics_tools)

            # E-commerce detection
            ecom_signals_found = sum(1 for s in self.ECOMMERCE_SIGNALS if s in text_lower)
            result.has_ecommerce = ecom_signals_found >= 3

            if result.cms in ["Shopify", "WooCommerce", "Magento", "BigCommerce"]:
                result.has_ecommerce = True
                result.ecommerce_platform = result.cms

            # Blog detection
            result.has_blog = any(s in text_lower for s in ["/blog", "/news", "/insights", "/articles"])

            # Mobile viewport
            viewport = soup.find("meta", attrs={"name": "viewport"})
            result.mobile_friendly = bool(viewport)

            # Structured data
            result.has_structured_data = bool(
                soup.find("script", attrs={"type": "application/ld+json"})
            )

            # Contact info
            email_pattern = re.compile(r'[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}')
            emails = email_pattern.findall(html)
            result.emails_found = [e for e in set(emails)
                                   if not any(x in e.lower() for x in
                                             ["noreply", "example", "schema.org", "@2x"])][:5]

            phone_pattern = re.compile(r'(?:\+44|0)[\s\-]?\d{2,4}[\s\-]?\d{3,4}[\s\-]?\d{3,4}')
            result.phones_found = list(set(phone_pattern.findall(html)))[:3]

            # Social links
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "linkedin.com/company" in href:
                    result.social_links["linkedin"] = href
                elif "twitter.com/" in href or "x.com/" in href:
                    result.social_links["twitter"] = href
                elif "facebook.com/" in href:
                    result.social_links["facebook"] = href
                elif "instagram.com/" in href:
                    result.social_links["instagram"] = href

            result.data_sources.append("website_scrape")

        except httpx.ConnectTimeout:
            result.notes = "Website connection timeout"
        except httpx.ConnectError:
            result.notes = "Website unreachable"
        except Exception as e:
            result.notes = f"Website analysis error: {e}"
            logger.debug(f"Website analyze error for {url}: {e}")

        return result


# ─────────────────────────────────────────────────────────────────
# CLEARBIT CLIENT
# ─────────────────────────────────────────────────────────────────
class ClearbitClient:
    def __init__(self):
        self.api_key = settings.CLEARBIT_API_KEY
        self.client = httpx.AsyncClient(timeout=15)

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    async def enrich_company(self, domain: str) -> Optional[dict]:
        if not self.available:
            return None
        try:
            resp = await self.client.get(
                f"https://company.clearbit.com/v2/companies/find",
                params={"domain": domain},
                headers={"Authorization": f"Bearer {self.api_key}"}
            )
            await asyncio.sleep(0.5)
            if resp.status_code == 200:
                return resp.json()
        except Exception as e:
            logger.debug(f"Clearbit enrich error: {e}")
        return None


# ─────────────────────────────────────────────────────────────────
# COMBINED ENRICHMENT ENGINE
# ─────────────────────────────────────────────────────────────────
class EnrichmentEngine:
    """
    Orchestrates all enrichment sources for a lead.
    Tries real APIs first, falls back to website scraping.
    """

    def __init__(self):
        self.pagespeed = PageSpeedClient()
        self.website = WebsiteAnalyzer()
        self.clearbit = ClearbitClient()

    async def enrich(self, domain: str, website_url: str = "",
                     company_name: str = "", industry: str = "") -> EnrichmentResult:
        """Full enrichment pipeline for a company."""
        url = website_url or (f"https://{domain}" if domain else "")
        result = EnrichmentResult(
            company_name=company_name,
            industry=industry
        )

        if not url:
            result.notes = "No URL to enrich"
            return result

        logger.info(f"Enriching: {url}")

        # 1. Website analysis (always run)
        website_data = await self.website.analyze(url)
        result.website_live = website_data.website_live
        result.website_title = website_data.website_title
        result.website_description = website_data.website_description
        result.has_ssl = website_data.has_ssl
        result.mobile_friendly = website_data.mobile_friendly
        result.has_ecommerce = website_data.has_ecommerce
        result.has_blog = website_data.has_blog
        result.has_google_analytics = website_data.has_google_analytics
        result.has_structured_data = website_data.has_structured_data
        result.meta_description_present = website_data.meta_description_present
        result.cms = website_data.cms
        result.ecommerce_platform = website_data.ecommerce_platform
        result.tech_stack = website_data.tech_stack
        result.analytics_tools = website_data.analytics_tools
        result.emails_found = website_data.emails_found
        result.phones_found = website_data.phones_found
        result.social_links = website_data.social_links
        result.data_sources.append("website_scrape")

        # 2. PageSpeed (always run — free API)
        if result.website_live:
            try:
                speed_data = await self.pagespeed.analyze(url)
                if "mobile" in speed_data:
                    result.pagespeed_mobile = speed_data["mobile"]["score"]
                    result.lcp_seconds = speed_data["mobile"]["lcp"]
                    result.cls_score = speed_data["mobile"]["cls"]
                    result.fcp_seconds = speed_data["mobile"]["fcp"]
                if "desktop" in speed_data:
                    result.pagespeed_desktop = speed_data["desktop"]["score"]
                result.performance_grade = result.to_performance_grade()
                result.data_sources.append("pagespeed")
            except Exception as e:
                logger.debug(f"PageSpeed failed for {url}: {e}")

        # 3. Clearbit (if configured)
        if self.clearbit.available and domain:
            clearbit_data = await self.clearbit.enrich_company(domain)
            if clearbit_data:
                result.company_name = clearbit_data.get("name") or result.company_name
                result.industry = clearbit_data.get("category", {}).get("industry") or result.industry
                result.employee_count = str(clearbit_data.get("metrics", {}).get("employees") or "")
                result.description = clearbit_data.get("description") or result.description
                result.location = clearbit_data.get("location") or result.location
                result.country = clearbit_data.get("geo", {}).get("country") or result.country
                result.data_sources.append("clearbit")

        # 4. Derive tags and compute completeness
        result.compute_tags()
        result.compute_completeness()

        logger.info(
            f"Enrichment complete for {domain}: "
            f"score={result.pagespeed_mobile}, "
            f"cms={result.cms}, "
            f"ecom={result.has_ecommerce}, "
            f"pain_tags={result.pain_point_tags}"
        )
        return result
