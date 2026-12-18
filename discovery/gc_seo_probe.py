"""Zero-dependency trilingual (EN/DE/FR) Google Autocomplete probe for GridCarta.

Collects live English, German, and French B2B search suggestions and buyer
questions across GridCarta's European power-grid intelligence domains (hosting
capacity, substations, BESS queues, data center siting, Redispatch 2.0,
negative wholesale prices, arbitrage spreads, and grid/market APIs & MCP).

Filters out consumer/residential, automotive/EV, tariff-comparison, career,
non-European utility, and acronym/entity-collision noise using word-boundary
regexes. Outputs are written strictly under gitignored
``data/02-gridcarta-grid/``.
"""

from __future__ import annotations

import argparse
import csv
import http.client
import json
import logging
import math
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

logger = logging.getLogger(__name__)

SUGGEST_BASE_URL = "https://suggestqueries.google.com/complete/search"
ALLOWED_SUGGEST_HOSTS = frozenset({"suggestqueries.google.com"})
USER_AGENT = "daas-labs-gridcarta-seo-probe/0.1 (research)"
DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_DELAY_SECONDS = 0.30
MAX_RESPONSE_BYTES = 1_048_576
CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
SUPPORTED_LANGUAGES: tuple[str, ...] = ("de", "en", "fr")
ALL_INTENTS: tuple[str, ...] = (
    "api_data_mcp",
    "bess_spreads_negative_prices",
    "hosting_capacity_substations",
    "queues_bess_datacenter",
    "question_informational",
    "redispatch_curtailment",
)
ALL_ARCHETYPES: tuple[str, ...] = (
    "bess_developers",
    "datacenter_siting",
    "enr_origination",
    "infra_funds_saas",
    "vpp_aggregators",
)


class SuggestProbeError(Exception):
    """Raised when an autocomplete query fails validation or upstream fetch."""


@dataclass(frozen=True)
class SeedSpec:
    """Definition of a single localized search seed query.

    Attributes:
        query: Raw localized seed string sent to Google Suggest.
        language: Two-letter ISO language code (``en``, ``de``, or ``fr``).
        country: Two-letter ISO country bias code (e.g. ``gb``, ``de``, ``fr``).
        intent_bucket: Coarse strategic intent bucket of the seed.
    """

    query: str
    language: str
    country: str
    intent_bucket: str


@dataclass(frozen=True)
class SuggestionRecord:
    """Normalized, deduplicated search suggestion with language, intent, and buyer tags.

    Attributes:
        suggestion: Exact suggestion string returned by Google Suggest.
        normalized: Lowercased, umlaut/ß/accent/separator-folded deduplication key.
        language: Detected primary language (``en``, ``de``, or ``fr``).
        locales: Sorted Google Suggest ``hl-gl`` locales that surfaced this query.
        intent: Classified primary search intent.
        is_question: Whether the suggestion is phrased as an EN/DE/FR question.
        noise_reason: Matched noise slug from ``NEGATIVE_NOISE_PATTERNS``, or ``None``.
        archetypes: Matched GridCarta B2B buyer archetypes (empty for noisy queries).
        matched_seeds: All seed queries that surfaced this suggestion.
    """

    suggestion: str
    normalized: str
    language: str
    locales: tuple[str, ...]
    intent: str
    is_question: bool
    noise_reason: str | None
    archetypes: tuple[str, ...]
    matched_seeds: tuple[str, ...]


class SuggestFetcher(Protocol):
    """Structural interface for fetching raw suggestion strings for one locale."""

    def fetch(self, query: str, *, language: str = "en", country: str = "gb") -> list[str]:
        """Return ordered autocomplete suggestions for ``query`` in ``(language, country)``."""
        ...


DEFAULT_SEEDS: tuple[SeedSpec, ...] = (
    # --- English (26 seeds: hl=en, gl=gb for pan-EU/FR and gl=de for DE-specific EN) ---
    SeedSpec("grid hosting capacity", "en", "gb", "hosting_capacity_substations"),
    SeedSpec("hosting capacity map", "en", "gb", "hosting_capacity_substations"),
    SeedSpec("substation hosting capacity", "en", "gb", "hosting_capacity_substations"),
    SeedSpec("grid capacity map europe", "en", "gb", "hosting_capacity_substations"),
    SeedSpec("european substation capacity api", "en", "gb", "api_data_mcp"),
    SeedSpec("european grid congestion", "en", "gb", "redispatch_curtailment"),
    SeedSpec("redispatch 2.0", "en", "de", "redispatch_curtailment"),
    SeedSpec("curtailment data germany", "en", "de", "redispatch_curtailment"),
    SeedSpec("bess arbitrage", "en", "gb", "bess_spreads_negative_prices"),
    SeedSpec("bess spread", "en", "gb", "bess_spreads_negative_prices"),
    SeedSpec("bess revenue germany", "en", "de", "bess_spreads_negative_prices"),
    SeedSpec("negative electricity prices europe", "en", "gb", "bess_spreads_negative_prices"),
    SeedSpec("negative electricity prices germany", "en", "de", "bess_spreads_negative_prices"),
    SeedSpec("negative electricity prices france", "en", "gb", "bess_spreads_negative_prices"),
    SeedSpec("bess germany", "en", "de", "queues_bess_datacenter"),
    SeedSpec("bess france", "en", "gb", "queues_bess_datacenter"),
    SeedSpec("grid connection queue europe", "en", "gb", "queues_bess_datacenter"),
    SeedSpec("data center grid connection", "en", "gb", "queues_bess_datacenter"),
    SeedSpec("data center power europe", "en", "gb", "queues_bess_datacenter"),
    SeedSpec("entso-e api", "en", "gb", "api_data_mcp"),
    SeedSpec("entso-e transparency api", "en", "gb", "api_data_mcp"),
    SeedSpec("epex spot api", "en", "gb", "api_data_mcp"),
    SeedSpec("day ahead price api", "en", "gb", "api_data_mcp"),
    SeedSpec("electricity price api europe", "en", "gb", "api_data_mcp"),
    SeedSpec("entso-e mcp", "en", "gb", "api_data_mcp"),
    SeedSpec("how to check grid capacity", "en", "gb", "question_informational"),
    # --- German (28 seeds: hl=de, gl=de) ---
    SeedSpec("redispatch 2.0", "de", "de", "redispatch_curtailment"),
    SeedSpec("redispatch daten", "de", "de", "redispatch_curtailment"),
    SeedSpec("redispatch 2.0 csv", "de", "de", "api_data_mcp"),
    SeedSpec("netztransparenz redispatch", "de", "de", "redispatch_curtailment"),
    SeedSpec("abregelung windkraft", "de", "de", "redispatch_curtailment"),
    SeedSpec("negative strompreise", "de", "de", "bess_spreads_negative_prices"),
    SeedSpec("negative strompreise deutschland", "de", "de", "bess_spreads_negative_prices"),
    SeedSpec("negative strompreise 2026", "de", "de", "bess_spreads_negative_prices"),
    SeedSpec("negative strompreise stunden", "de", "de", "bess_spreads_negative_prices"),
    SeedSpec("strompreis spread", "de", "de", "bess_spreads_negative_prices"),
    SeedSpec("afrr preise", "de", "de", "bess_spreads_negative_prices"),
    SeedSpec("regelenergie preise", "de", "de", "bess_spreads_negative_prices"),
    SeedSpec("bess netzanschluss", "de", "de", "queues_bess_datacenter"),
    SeedSpec("großspeicher netzanschluss", "de", "de", "queues_bess_datacenter"),
    SeedSpec("großspeicher deutschland", "de", "de", "queues_bess_datacenter"),
    SeedSpec("batteriespeicher netzanschluss", "de", "de", "queues_bess_datacenter"),
    SeedSpec("batteriespeicher umspannwerk", "de", "de", "hosting_capacity_substations"),
    SeedSpec("umspannwerk kapazität", "de", "de", "hosting_capacity_substations"),
    SeedSpec("umspannwerk karte deutschland", "de", "de", "hosting_capacity_substations"),
    SeedSpec("netzkapazität deutschland", "de", "de", "hosting_capacity_substations"),
    SeedSpec("rechenzentrum netzanschluss", "de", "de", "queues_bess_datacenter"),
    SeedSpec("marktstammdatenregister speicher", "de", "de", "queues_bess_datacenter"),
    SeedSpec("marktstammdatenregister api", "de", "de", "api_data_mcp"),
    SeedSpec("marktstammdatenregister download", "de", "de", "api_data_mcp"),
    SeedSpec("smard api", "de", "de", "api_data_mcp"),
    SeedSpec("smard daten", "de", "de", "api_data_mcp"),
    SeedSpec("netztransparenz api", "de", "de", "api_data_mcp"),
    SeedSpec("energy charts api", "de", "de", "api_data_mcp"),
    # --- French (26 seeds: hl=fr, gl=fr) ---
    SeedSpec("capareseau", "fr", "fr", "hosting_capacity_substations"),
    SeedSpec("capacité d'accueil réseau électrique", "fr", "fr", "hosting_capacity_substations"),
    SeedSpec("capacité d'accueil rte", "fr", "fr", "hosting_capacity_substations"),
    SeedSpec("poste source rte", "fr", "fr", "hosting_capacity_substations"),
    SeedSpec("poste source enedis", "fr", "fr", "hosting_capacity_substations"),
    SeedSpec("poste source carte", "fr", "fr", "hosting_capacity_substations"),
    SeedSpec("s3renr", "fr", "fr", "hosting_capacity_substations"),
    SeedSpec("s3renr quote part", "fr", "fr", "hosting_capacity_substations"),
    SeedSpec("file d'attente rte", "fr", "fr", "queues_bess_datacenter"),
    SeedSpec("file d'attente raccordement rte", "fr", "fr", "queues_bess_datacenter"),
    SeedSpec("stockage batterie bess", "fr", "fr", "queues_bess_datacenter"),
    SeedSpec("stockage batterie france", "fr", "fr", "queues_bess_datacenter"),
    SeedSpec("stockage batterie rte", "fr", "fr", "queues_bess_datacenter"),
    SeedSpec("raccordement bess", "fr", "fr", "queues_bess_datacenter"),
    SeedSpec("raccordement batterie", "fr", "fr", "queues_bess_datacenter"),
    SeedSpec("data center rte", "fr", "fr", "queues_bess_datacenter"),
    SeedSpec("raccordement data center rte", "fr", "fr", "queues_bess_datacenter"),
    SeedSpec("prix négatifs électricité", "fr", "fr", "bess_spreads_negative_prices"),
    SeedSpec("prix négatifs électricité france", "fr", "fr", "bess_spreads_negative_prices"),
    SeedSpec("prix négatifs électricité heures", "fr", "fr", "bess_spreads_negative_prices"),
    SeedSpec("afrr rte", "fr", "fr", "bess_spreads_negative_prices"),
    SeedSpec("open data réseaux énergies", "fr", "fr", "api_data_mcp"),
    SeedSpec("odre rte", "fr", "fr", "api_data_mcp"),
    SeedSpec("api rte", "fr", "fr", "api_data_mcp"),
    SeedSpec("api enedis", "fr", "fr", "api_data_mcp"),
    SeedSpec("qu'est ce que le s3renr", "fr", "fr", "question_informational"),
)

_LOCALE_CODE_RE: re.Pattern[str] = re.compile(r"^[a-zA-Z]{2}$")
_PUNCT_TO_SPACE_RE: re.Pattern[str] = re.compile(r"['\u2019`\-/]+")

# Trilingual explicit interrogatives (EN + DE + FR), including German topic-first
# questions surfaced live by Google Suggest (e.g. "redispatch 2.0 was ist das").
_QUESTION_STARTER_RE: re.Pattern[str] = re.compile(
    r"^(?:"
    # English
    r"what\s+(?:is|are|does)|how\s+(?:to|does|do|much|many|big|long)|why\s+(?:is|are|do)"
    r"|where\s+(?:to|can|is)|when\s+(?:is|are|do)|can\s+(?:you|i|we)"
    r"|is\s+(?:there|it|electricity|arbitrage|power|highgate)"
    # German
    r"|was\s+(?:ist|sind|kostet|bedeutet)|wie\s+(?:finde|hoch|viele|funktioniert|lange|kann)"
    r"|welche[rnms]?\b|warum\b|wo\s+(?:finde|kann|gibt)|wann\b"
    # French
    r"|comment\b|qu\s+est\s+ce\b|ou\s+(?:trouver|consulter|voir)\b|pourquoi\b|combien\b"
    r"|quels?\b|quelles?\b|est\s+ce\s+que\b|peut\s+on\b"
    r")\b"
    r"|\b(?:was\s+ist\s+das|welche\s+anlagen\s+sind\s+betroffen)\b"
)

# Ordered non-target B2C/noise regex patterns using strict word boundaries.
# Categories are checked in order so narrower reasons (e.g. careers) take
# precedence over generic collision patterns.
NEGATIVE_NOISE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "careers",
        re.compile(
            r"\b(?:gehalt|jobs?|stellenangebot\w*|karriere|ausbildung|beruf|praktikum"
            r"|salary|salaries|careers?|hiring|recrutement|emploi|offres?\s+d\s+emploi"
            r"|salaire|fiche\s+metier|concours|technicien\s+poste\s+source)\b"
        ),
    ),
    (
        "residential_home_solar_battery",
        re.compile(
            r"\b(?:hausbatterie\w*|heimspeicher\w*|balkonkraftwerk\w*|einfamilienhaus"
            r"|eigenheim|privathaushalt\w*|particuliers?|autoconsommation(?:\s+collective)?"
            r"|batterie\s+domestique|maison|home\s+battery|residential\s+solar|powerwall"
            r"|plug\s+and\s+play|zendure|enphase|home\s+assistant|linky|pdl|api\s+conso"
            r"|enedis\s+api\s+acc|api\s+enedis\s+acc"
            r"|batteriespeicher\s+ohne\s+netzanschluss|panneau\s+solaire|batterie\s+solaire)\b"
        ),
    ),
    (
        "residential_mastr_chore",
        re.compile(
            r"\bmarktstammdatenregister\b.*\b(?:anmelden|melden|hinzufugen|registrieren"
            r"|nachmelden|eintragen|ungepruft|speichererweiterung|app\s+download|pdf\s+download)\b"
        ),
    ),
    (
        "consumer_ev_automotive",
        re.compile(
            r"\b(?:wallbox\w*|bornes?\s+de\s+recharge|voiture\s+electrique|batterie\s+voiture"
            r"|montage\s+batterie|elektroauto\w*|ev\s+charger\w*|evcc)\b"
        ),
    ),
    (
        "consumer_tariff_bills",
        re.compile(
            r"\b(?:stromtarif\w*|strompreis\s+vergleich\w*|tarif\s+bleu|edf\s+tarif"
            r"|tempo|prix\s+negatif\s+edf|heures\s+creuses|prix\s+kwh|electricity\s+bill\w*"
            r"|energy\s+supplier\w*|check24|verivox|tibber|octopus"
            r"|is\s+electricity\s+(?:expensive|cheap)|why\s+is\s+electricity\s+so\s+expensive"
            r"|cost\s+of\s+electricity\s+in\s+european\s+countries"
            r"|european\s+electricity\s+prices\s+by\s+country)\b"
        ),
    ),
    (
        "non_europe_utility",
        re.compile(
            r"\b(?:ercot|pjm|caiso|miso|nyiso|nyseg|comed|xcel|ameren|pepco|luma"
            r"|con\s+edison|seattle|texas|massachusetts"
            r"|national\s+grid\s+hosting\s+capacity\s+map\s+(?:ny|ma)"
            r"|us\s+(?:battery\s+storage|grid\s+connection)|australia|transpower)\b"
        ),
    ),
    (
        "off_topic_collision",
        re.compile(
            r"\b(?:bess\s+armstrong|frances\s+mcdormand|bess\s+spreadsheet|rte\s+investigates"
            r"|highgate|congestion\s+zone|google\s+maps|grid\s+in\s+a\s+map"
            r"|power\s+plug\s+types|after\s+prices|week\s+in\s+germany|phd\s+cost"
            r"|german\s+companies\s+by\s+revenue|is\s+arbitrage\s+legal|arbitrage\s+ideas"
            r"|arbitragem|is\s+power\s+market\s+legit|power\s+market\s+reviews|que\s+es\s+el\s+eap"
            r"|how\s+big\s+is\s+a\s+substation|ordre\s+(?:api|rte|open\s+data)"
            r"|grid\s+connection\s+meaning|day\s+ahead\s+meaning|how\s+to\s+check\s+capacity"
            r"|smard1)\b"
        ),
    ),
    (
        "navigational_url_junk",
        re.compile(r"\bhttps?\s+www\b|\bapp\s+download\b"),
    ),
)

# In EU power markets, bare "mcp" can collide with Market Clearing Price (EPEX/Nord Pool).
# Require explicit developer/AI/platform context before routing "mcp" to api_data_mcp.
_DEV_MCP_RE: re.Pattern[str] = re.compile(
    r"\bmcp\b(?=.*\b(?:servers?|serveurs?|claude|anthropic|llm|agents?|ai|ia|api"
    r"|entso\s+e|entsoe|smard|odre|gridcarta|client)\b)"
    r"|\b(?:servers?|serveurs?|claude|anthropic|llm|agents?|ai|ia|api"
    r"|entso\s+e|entsoe|smard|odre|gridcarta|client)\b.*\bmcp\b"
)
_MARKET_MCP_RE: re.Pattern[str] = re.compile(
    r"\b(?:market\s+clearing\s+price|epex\s+mcp|day\s+ahead\s+mcp|spot\s+mcp|clearing\s+mcp)\b"
)

_INTENT_API_STRONG_RE: re.Pattern[str] = re.compile(
    r"\b(?:apis?|rest\s+api|restful|web\s+api|python|csv|json|parquet|geojson"
    r"|shapefile|shp|gis|sig|qgis|webhooks?|swagger|openapi|sdk"
    r"|(?:daten|data|bulk|xml|csv)\s+download)\b"
)
_INTENT_REDISPATCH_RE: re.Pattern[str] = re.compile(
    r"\b(?:redispatch\w*|abregelung\w*|einspeisemanagement|curtailment|grid\s+congestion)\b"
)
_INTENT_SPREADS_PRICES_RE: re.Pattern[str] = re.compile(
    r"\b(?:negative\s+(?:electricity|energy|power|wholesale(?:\s+power)?)\s+prices?"
    r"|negative\s+strompreise?|prix\s+negatifs?|heures\s+prix\s+negatifs?"
    r"|prix\s+electricite\s+negatifs?|prix\s+negatif\s+energie"
    r"|arbitrages?|spreads?|bess\s+revenues?|revenue\s+stack|revenue\s+index"
    r"|afrr|mfrr|fcr|regelenergie|reserve\s+(?:primaire|secondaire)"
    r"|instantaneous\s+reserve|day\s+ahead\s+prices?|prix\s+spot)\b"
)
_INTENT_HOSTING_SUBSTATION_RE: re.Pattern[str] = re.compile(
    r"\b(?:hosting\s+capacity|capareseau|capacite\s+d\s+accueil|capacite\s+poste\s+source"
    r"|postes?\s+sources?|s3renr|quote\s+part|umspannwerk\w*|netzkapazitat\w*"
    r"|substations?|grid\s+capacity\s+map|european\s+grid\s+capacity\s+map)\b"
)
_INTENT_QUEUES_BESS_DC_RE: re.Pattern[str] = re.compile(
    r"\b(?:connection\s+queues?|grid\s+connection|grid\s+access|netzanschluss\w*"
    r"|raccordement\w*|file\s+d\s+attente|grossspeicher\w*|batteriegrossspeicher\w*"
    r"|bess|stockage\s+(?:d\s+energie\s+par\s+|electricite\s+)?batterie"
    r"|data\s+cent(?:er|re)s?|rechenzentr\w*|marktstammdatenregister|mastr)\b"
)
_INTENT_API_SOFT_RE: re.Pattern[str] = re.compile(
    r"\b(?:smard|entso\s+e|entsoe|netztransparenz|odre|open\s+data|datenbank"
    r"|datenportal|datenplattform|datasets?|donnees)\b"
)

# Language cues for resolving cross-locale suggestions (e.g. German strings
# returned by hl=en&gl=de). Cognates shared across languages (e.g. "france",
# "europe", "documentation", "python", "data center") are intentionally omitted
# so locale fallback handles bilingual developer terms deterministically.
_GERMAN_CUE_RE: re.Pattern[str] = re.compile(
    r"\b(?:deutschland|strompreise?|stunden|ubersicht|tabelle|prognose|heute|nutzen"
    r"|daten|datenbank|datenportal|datenplattform|massnahmen|kosten|einfach|erklart"
    r"|ausgleich|entschadigung|dienstleister|gesetz|bedeutung|erklarung|welche|anlagen"
    r"|betroffen|grossspeicher\w*|batteriespeicher\w*|batteriegrossspeicher\w*"
    r"|netzanschluss\w*|umspannwerk\w*|netzkapazitat\w*|marktstammdatenregister|mastr"
    r"|regelenergie|preisentwicklung|preise|abregelung\w*|windkraft\w*|rechenzentr\w*"
    r"|strombedarf|privilegierung|entfernung|neben|nahe|geplante|ausbau|zubau"
    r"|osterreich|schweiz|bayernwerk|bnetza|bdew|netz\s+no|fraunhofer|was\s+ist|was\s+kostet)\b"
)
_FRENCH_CUE_RE: re.Pattern[str] = re.compile(
    r"\b(?:capareseau|capacite|accueil|reseaux?|electrique|electricite|postes?\s+sources?"
    r"|enedis|s3renr|quote\s+part|file\s+d\s+attente|raccordement\w*|stockage|batterie"
    r"|prix|negatifs?|heures|reseaux\s+energies|odre|carte|cartographie|schema|definition"
    r"|bretagne|normandie|occitanie|nouvelle\s+aquitaine|grand\s+est|pays\s+de\s+la\s+loire"
    r"|hauts\s+de\s+france|centre\s+val\s+de\s+loire|aura|brive|rueil\s+malmaison|grand\s+port"
    r"|reserve|primaire|secondaire|besoin|projet|entreprise|qu\s+est\s+ce|comment)\b"
)
_ENGLISH_CUE_RE: re.Pattern[str] = re.compile(
    r"\b(?:european|germany|spain|uk|belgium|ireland|electricity|power|prices?"
    r"|wholesale|negative|hosting|capacity|map|substation|connection|queue|reform"
    r"|requirements|issues|fee|process|demand|consumption|centres?"
    r"|transparency|platform|key|token|access|status|down|guide|request"
    r"|free|curtailment|congestion|revenues?|stack|index|market|installed"
    r"|exemption|instantaneous|spread|what\s+is|how\s+to|why\s+is)\b"
)

# Buyer archetype matching patterns (evaluated strictly on clean, non-noise queries).
_ARCHETYPE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "bess_developers",
        re.compile(
            r"\b(?:bess|grossspeicher\w*|batteriegrossspeicher\w*|batteriespeicher\w*"
            r"|stockage\s+(?:d\s+energie\s+par\s+|electricite\s+)?batterie|batterie\s+stockage"
            r"|hosting\s+capacity|grid\s+capacity|grid\s+code|capareseau|capacite\s+d\s+accueil"
            r"|postes?\s+sources?|umspannwerk\w*|netzkapazitat\w*|substations?|s3renr|quote\s+part"
            r"|connection\s+queues?|grid\s+connection|netzanschluss\w*|raccordement\w*"
            r"|file\s+d\s+attente|arbitrages?|spreads?|revenue\s+stack|revenue\s+index"
            r"|negative\s+(?:electricity|energy|power|wholesale(?:\s+power)?)\s+prices?"
            r"|negative\s+strompreise?|prix\s+negatifs?|prix\s+electricite\s+negatifs?"
            r"|afrr|mfrr|fcr|regelenergie|instantaneous\s+reserve|redispatch\w*|curtailment"
            r"|marktstammdatenregister|mastr)\b"
        ),
    ),
    (
        "datacenter_siting",
        re.compile(
            r"\b(?:data\s+cent(?:er|re)s?|rechenzentr\w*|hosting\s+capacity|grid\s+capacity"
            r"|substations?|umspannwerk\w*|netzkapazitat\w*|postes?\s+sources?|capacite\s+d\s+accueil"
            r"|connection\s+queues?|grid\s+connection|grid\s+access|netzanschluss\w*"
            r"|raccordement\w*|file\s+d\s+attente|grid\s+congestion)\b"
        ),
    ),
    (
        "enr_origination",
        re.compile(
            r"\b(?:hosting\s+capacity|grid\s+capacity|grid\s+code|capareseau|capacite\s+d\s+accueil"
            r"|postes?\s+sources?|s3renr|quote\s+part|umspannwerk\w*|netzkapazitat\w*|substations?"
            r"|connection\s+queues?|grid\s+connection|netzanschluss\w*|raccordement\w*"
            r"|file\s+d\s+attente|redispatch\w*|abregelung\w*|windkraft\w*|curtailment"
            r"|einspeisemanagement|grid\s+congestion|pv\s+negative\s+strompreise"
            r"|negative\s+(?:electricity|energy|power|wholesale(?:\s+power)?)\s+prices?"
            r"|negative\s+strompreise?|prix\s+negatifs?|prix\s+electricite\s+negatifs?)\b"
        ),
    ),
    (
        "infra_funds_saas",
        re.compile(
            r"\b(?:apis?|rest\s+api|restful|web\s+api|python|csv|json|parquet|geojson|gis|sig"
            r"|qgis|swagger|openapi|sdk|entso\s+e|entsoe|smard|netztransparenz|epex|nordpool"
            r"|energy\s+charts|odre|open\s+data|marktstammdatenregister|mastr|daten\s+download"
            r"|datenbank|datenportal|datenplattform|bess\s+revenues?|revenue\s+stack"
            r"|revenue\s+index|installed\s+capacity|grossspeicher\s+deutschland"
            r"|geplante\s+grossspeicher|ausbau\s+grossspeicher|zubau\s+grossspeicher"
            r"|projet\s+stockage\s+batterie|data\s+cent(?:er|re)\s+(?:power|electricity|energy)"
            r"|grid\s+connection\s+queue\s+data)\b"
        ),
    ),
    (
        "vpp_aggregators",
        re.compile(
            r"\b(?:arbitrages?|spreads?|afrr|mfrr|fcr|regelenergie|reserve\s+(?:primaire|secondaire)"
            r"|instantaneous\s+reserve|bess\s+revenues?|revenue\s+stack|revenue\s+index"
            r"|negative\s+(?:electricity|energy|power|wholesale(?:\s+power)?)\s+prices?"
            r"|negative\s+strompreise?|prix\s+negatifs?|prix\s+electricite\s+negatifs?"
            r"|day\s+ahead|epex|nordpool|prix\s+spot|redispatch\w*|curtailment|abregelung\w*"
            r"|vpps?|entso\s+e|smard|netztransparenz)\b"
        ),
    ),
)


def normalize_text(value: str) -> str:
    """Return a lowercased, umlaut/ß/accent/ligature- and separator-folded key.

    Expands German ``ß`` to ``ss`` and French ``œ``/``æ`` to ``oe``/``ae``,
    strips NFKD combining marks (so ``ä``/``ö``/``ü``/``é`` fold cleanly to
    ASCII base characters), replaces apostrophes/backticks/hyphens/slashes with
    spaces, and collapses whitespace.

    Args:
        value: Arbitrary EN/DE/FR text string.

    Returns:
        Normalized string suitable for deduplication and word-boundary matching.
    """
    folded = value.strip().lower().replace("ß", "ss").replace("œ", "oe").replace("æ", "ae")
    decomposed = unicodedata.normalize("NFKD", folded)
    stripped_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    spaced = _PUNCT_TO_SPACE_RE.sub(" ", stripped_marks)
    return " ".join(spaced.split())


def classify_noise(query: str) -> str | None:
    """Return a noise category slug when ``query`` is outside GridCarta B2B scope.

    Args:
        query: Raw EN/DE/FR search query.

    Returns:
        Matched noise slug from ``NEGATIVE_NOISE_PATTERNS``, or ``None`` for
        in-scope B2B queries.
    """
    folded = normalize_text(query)
    if not folded:
        return None
    for reason, pattern in NEGATIVE_NOISE_PATTERNS:
        if pattern.search(folded):
            return reason
    return None


def clean_suggestions(
    suggestions: Iterable[str],
) -> tuple[list[str], list[tuple[str, str]]]:
    """Whitespace-normalize, deduplicate, and filter noise from raw suggestions.

    Preserves first-seen display casing and relative order while deduplicating
    by ``normalize_text``. Queries matching ``NEGATIVE_NOISE_PATTERNS`` are
    placed in ``rejected`` alongside their matched reason slug.

    Args:
        suggestions: Raw suggestion strings from one or more Suggest responses.

    Returns:
        Tuple ``(clean, rejected)`` where ``clean`` is the list of in-scope
        B2B suggestions and ``rejected`` is a list of ``(suggestion, reason)``
        pairs filtered out as noise.
    """
    seen_norms: set[str] = set()
    clean: list[str] = []
    rejected: list[tuple[str, str]] = []

    for raw in suggestions:
        collapsed = " ".join(raw.strip().split())
        norm = normalize_text(collapsed)
        if not norm or norm in seen_norms:
            continue
        seen_norms.add(norm)
        reason = classify_noise(collapsed)
        if reason is not None:
            rejected.append((collapsed, reason))
        else:
            clean.append(collapsed)
    return clean, rejected


def is_question_query(query: str) -> bool:
    """Return True when an EN/DE/FR query is phrased as an explicit question.

    Args:
        query: Raw EN/DE/FR search query.

    Returns:
        True if the query ends with ``?`` or starts with a recognized EN/DE/FR
        interrogative phrase.
    """
    stripped = query.strip()
    if not stripped:
        return False
    if stripped.endswith("?"):
        return True
    return _QUESTION_STARTER_RE.search(normalize_text(stripped)) is not None


def detect_language(query: str, fallback_language: str = "en") -> str:
    """Detect whether a suggestion is primarily English, German, or French.

    Counts word-boundary lexical cues across EN, DE, and FR so cross-locale
    responses (for example German strings returned under ``hl=en&gl=de``) are
    attributed to their actual language rather than seed order.

    Args:
        query: Search suggestion string.
        fallback_language: Language code used when cue counts tie or are zero.

    Returns:
        One of ``en``, ``de``, or ``fr``.
    """
    folded = normalize_text(query)
    scores = {
        "de": len(_GERMAN_CUE_RE.findall(folded)),
        "fr": len(_FRENCH_CUE_RE.findall(folded)),
        "en": len(_ENGLISH_CUE_RE.findall(folded)),
    }
    best_score = max(scores.values())
    if best_score == 0:
        return fallback_language
    winners = [lang for lang, score in scores.items() if score == best_score]
    if len(winners) == 1:
        return winners[0]
    if fallback_language in winners:
        return fallback_language
    return sorted(winners)[0]


def classify_intent(query: str, fallback_bucket: str) -> str:
    """Classify a collected EN/DE/FR suggestion into a GridCarta intent bucket.

    Precedence order:
    1. Explicit EN/DE/FR interrogatives -> ``question_informational``
    2. Developer-qualified MCP or strong API/CSV/Python/GIS/bulk-download tokens
       -> ``api_data_mcp``
    3. Market-clearing-price MCP disambiguation -> ``bess_spreads_negative_prices``
    4. Redispatch 2.0 / curtailment / congestion -> ``redispatch_curtailment``
    5. Negative prices / BESS arbitrage spreads / aFRR balancing
       -> ``bess_spreads_negative_prices``
    6. Hosting capacity / substations / Caparéseau / S3REnR / Umspannwerke
       -> ``hosting_capacity_substations``
    7. Connection queues / BESS pipelines / Data centers / MaStR
       -> ``queues_bess_datacenter``
    8. Soft data-portal tokens (ENTSO-E, SMARD, Netztransparenz, ODRÉ)
       -> ``api_data_mcp``
    9. ``fallback_bucket``

    Args:
        query: Collected suggestion string.
        fallback_bucket: Originating seed's coarse intent bucket.

    Returns:
        One of the canonical intent strings in ``ALL_INTENTS``.
    """
    stripped = query.strip()
    folded = normalize_text(stripped)
    if is_question_query(stripped):
        return "question_informational"
    if _DEV_MCP_RE.search(folded) or _INTENT_API_STRONG_RE.search(folded):
        return "api_data_mcp"
    if _MARKET_MCP_RE.search(folded):
        return "bess_spreads_negative_prices"
    if _INTENT_REDISPATCH_RE.search(folded):
        return "redispatch_curtailment"
    if _INTENT_SPREADS_PRICES_RE.search(folded):
        return "bess_spreads_negative_prices"
    if _INTENT_HOSTING_SUBSTATION_RE.search(folded):
        return "hosting_capacity_substations"
    if _INTENT_QUEUES_BESS_DC_RE.search(folded):
        return "queues_bess_datacenter"
    if _INTENT_API_SOFT_RE.search(folded):
        return "api_data_mcp"
    return fallback_bucket


def detect_archetypes(query: str) -> tuple[str, ...]:
    """Tag which GridCarta buyer archetypes match an EN/DE/FR query.

    Returns an empty tuple for any query matched by ``NEGATIVE_NOISE_PATTERNS``.
    Developer-qualified MCP queries explicitly tag ``infra_funds_saas``, whereas
    bare market-clearing-price MCP queries tag ``vpp_aggregators`` instead.

    Args:
        query: Collected search suggestion string.

    Returns:
        Sorted tuple of matching archetype slugs from ``ALL_ARCHETYPES``.
    """
    if classify_noise(query) is not None:
        return ()
    folded = normalize_text(query)
    matched = [name for name, pattern in _ARCHETYPE_PATTERNS if pattern.search(folded)]
    if _DEV_MCP_RE.search(folded):
        matched.append("infra_funds_saas")
    if _MARKET_MCP_RE.search(folded):
        matched.append("vpp_aggregators")
    return tuple(sorted(set(matched)))


def neutralize_csv_cell(value: str) -> str:
    """Neutralize spreadsheet formula-injection prefixes in a CSV cell.

    Args:
        value: Raw string cell value.

    Returns:
        Cell value prefixed with ``'`` if it starts with a formula trigger.
    """
    if value.startswith(CSV_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def build_suggest_url(query: str, language: str = "en", country: str = "gb") -> str:
    """Build and validate a Google Suggest endpoint URL for a locale.

    Args:
        query: Search string to expand.
        language: Two-letter ISO UI language code (e.g. ``en``, ``de``, ``fr``).
        country: Two-letter ISO country bias code (e.g. ``gb``, ``de``, ``fr``).

    Returns:
        Validated HTTPS URL pointing strictly to ``suggestqueries.google.com``.

    Raises:
        SuggestProbeError: If ``query`` is blank, ``language``/``country`` is
            not a two-letter ASCII code, or URL host validation fails.
    """
    cleaned = query.strip()
    if not cleaned:
        raise SuggestProbeError("Seed query must not be empty.")
    if not _LOCALE_CODE_RE.fullmatch(language):
        raise SuggestProbeError(f"Invalid two-letter language code: {language!r}")
    if not _LOCALE_CODE_RE.fullmatch(country):
        raise SuggestProbeError(f"Invalid two-letter country code: {country!r}")
    params = urllib.parse.urlencode(
        {
            "client": "firefox",
            "hl": language.lower(),
            "gl": country.lower(),
            "q": cleaned,
        }
    )
    url = f"{SUGGEST_BASE_URL}?{params}"
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_SUGGEST_HOSTS:
        raise SuggestProbeError(f"Disallowed autocomplete endpoint URL: {url}")
    return url


def parse_suggest_payload(raw_bytes: bytes) -> list[str]:
    """Parse a Google Suggest Firefox JSON payload into a list of strings.

    Expected upstream JSON shape: ``[query_str, [suggestion_1, suggestion_2, ...]]``.

    Args:
        raw_bytes: Raw UTF-8 or Latin-1 HTTP response body.

    Returns:
        Cleaned, non-empty list of suggestion strings.

    Raises:
        SuggestProbeError: If payload is malformed JSON or unexpected structure.
    """
    if not raw_bytes:
        return []
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1")

    try:
        parsed: object = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SuggestProbeError(f"Invalid JSON in autocomplete response: {exc}") from exc

    if not isinstance(parsed, list) or len(parsed) < 2 or not isinstance(parsed[1], list):
        raise SuggestProbeError("Unexpected Google Suggest response structure.")

    results: list[str] = []
    for item in parsed[1]:
        if isinstance(item, str):
            stripped = " ".join(item.strip().split())
            if stripped:
                results.append(stripped)
    return results


class GoogleSuggestFetcher:
    """HTTP client fetching live suggestions from Google Suggest across locales.

    Attributes:
        timeout: Socket timeout per HTTP request in seconds.
    """

    def __init__(self, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self.timeout = timeout

    def fetch(self, query: str, *, language: str = "en", country: str = "gb") -> list[str]:
        """Fetch live autocomplete suggestions for a single localized query.

        Args:
            query: Localized seed query string.
            language: Two-letter ISO UI language code.
            country: Two-letter ISO country code.

        Returns:
            List of suggested search strings.

        Raises:
            SuggestProbeError: On HTTP error, timeout, or oversized response.
        """
        url = build_suggest_url(query, language=language, country=country)
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
                "Accept-Language": f"{language.lower()}-{country.upper()},{language.lower()};q=0.9",
                "Connection": "close",
            },
        )
        try:
            # build_suggest_url() restricts url to https:// and ALLOWED_SUGGEST_HOSTS.
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            raise SuggestProbeError(
                f"Autocomplete request failed for {query!r} ({language}-{country}): {exc}"
            ) from exc

        if len(body) > MAX_RESPONSE_BYTES:
            raise SuggestProbeError(f"Autocomplete response exceeded {MAX_RESPONSE_BYTES} bytes.")
        return parse_suggest_payload(body)


def run_probe(
    seeds: tuple[SeedSpec, ...],
    fetcher: SuggestFetcher,
    delay_seconds: float = DEFAULT_DELAY_SECONDS,
) -> tuple[list[SuggestionRecord], list[str]]:
    """Run trilingual autocomplete expansion across all seeds and deduplicate.

    Uses ``clean_suggestions`` as the canonical noise-classification boundary
    while retaining rejected suggestions with their ``noise_reason`` populated
    so downstream keyword maps maintain zero silent omissions.

    Args:
        seeds: Ordered tuple of localized ``SeedSpec`` definitions.
        fetcher: Implementation of ``SuggestFetcher`` (live HTTP or test double).
        delay_seconds: Polite pause between consecutive HTTP requests.

    Returns:
        Tuple ``(records, errors)`` containing deduplicated ``SuggestionRecord``
        objects sorted cleanly (clean before noise, then by seed hit frequency,
        language, intent, and normalized key) plus non-fatal seed errors.
    """
    seen_display: dict[str, str] = {}
    seen_seeds: dict[str, list[str]] = {}
    seen_locales: dict[str, set[str]] = {}
    seen_fallback_intent: dict[str, str] = {}
    errors: list[str] = []

    for index, seed in enumerate(seeds):
        if index > 0 and delay_seconds > 0:
            time.sleep(delay_seconds)
        locale_tag = f"{seed.language.lower()}-{seed.country.lower()}"
        seed_label = f"[{locale_tag}] {seed.query}"
        try:
            suggestions = fetcher.fetch(
                seed.query,
                language=seed.language,
                country=seed.country,
            )
        except SuggestProbeError as exc:
            logger.warning("Seed failed (%s): %s", seed_label, exc)
            errors.append(f"{seed_label}: {exc}")
            continue

        for raw_suggestion in suggestions:
            collapsed = " ".join(raw_suggestion.strip().split())
            norm = normalize_text(collapsed)
            if not norm:
                continue
            if norm not in seen_display:
                seen_display[norm] = collapsed
                seen_seeds[norm] = [seed_label]
                seen_locales[norm] = {locale_tag}
                seen_fallback_intent[norm] = seed.intent_bucket
            else:
                if seed_label not in seen_seeds[norm]:
                    seen_seeds[norm].append(seed_label)
                seen_locales[norm].add(locale_tag)

    clean_list, rejected_pairs = clean_suggestions(seen_display.values())
    noise_by_norm: dict[str, str | None] = {normalize_text(item): None for item in clean_list}
    for rejected_text, reason in rejected_pairs:
        noise_by_norm[normalize_text(rejected_text)] = reason

    records: list[SuggestionRecord] = []
    for norm, display in seen_display.items():
        noise_reason = noise_by_norm.get(norm)
        sorted_locales = tuple(sorted(seen_locales[norm]))
        # Use sorted locale language as order-independent fallback for bilingual terms.
        deterministic_fallback_lang = sorted_locales[0].split("-")[0]
        records.append(
            SuggestionRecord(
                suggestion=display,
                normalized=norm,
                language=detect_language(display, deterministic_fallback_lang),
                locales=sorted_locales,
                intent=classify_intent(display, seen_fallback_intent[norm]),
                is_question=is_question_query(display),
                noise_reason=noise_reason,
                archetypes=() if noise_reason is not None else detect_archetypes(display),
                matched_seeds=tuple(seen_seeds[norm]),
            )
        )

    records.sort(
        key=lambda rec: (
            rec.noise_reason is not None,
            -len(rec.matched_seeds),
            rec.language,
            rec.intent,
            rec.normalized,
        )
    )
    return records, errors


def write_outputs(
    records: list[SuggestionRecord],
    errors: list[str],
    output_dir: Path,
    seed_count: int,
) -> tuple[Path, Path]:
    """Persist trilingual probe results as structured JSON and Excel-safe CSV.

    Args:
        records: Deduplicated ``SuggestionRecord`` list (clean and noisy).
        errors: Any non-fatal seed fetch error strings.
        output_dir: Destination directory (typically gitignored ``data/02-gridcarta-grid``).
        seed_count: Total number of seed queries executed.

    Returns:
        Tuple of ``(json_path, csv_path)``.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "gc_seo_suggestions.json"
    csv_path = output_dir / "gc_seo_suggestions.csv"

    intent_counts: dict[str, int] = {intent: 0 for intent in ALL_INTENTS}
    clean_intent_counts: dict[str, int] = {intent: 0 for intent in ALL_INTENTS}
    language_counts: dict[str, dict[str, int]] = {
        lang: {"total": 0, "clean": 0, "noise": 0} for lang in SUPPORTED_LANGUAGES
    }
    noise_counts: dict[str, int] = {}
    clean_count = 0
    noise_count = 0
    question_count = 0

    for rec in records:
        intent_counts[rec.intent] = intent_counts.get(rec.intent, 0) + 1
        lang_bucket = language_counts.setdefault(rec.language, {"total": 0, "clean": 0, "noise": 0})
        lang_bucket["total"] += 1
        if rec.noise_reason is None:
            clean_count += 1
            lang_bucket["clean"] += 1
            clean_intent_counts[rec.intent] = clean_intent_counts.get(rec.intent, 0) + 1
        else:
            noise_count += 1
            lang_bucket["noise"] += 1
            noise_counts[rec.noise_reason] = noise_counts.get(rec.noise_reason, 0) + 1
        if rec.is_question:
            question_count += 1

    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "seed_count": seed_count,
        "unique_suggestions": len(records),
        "clean_suggestions": clean_count,
        "noise_suggestions": noise_count,
        "question_count": question_count,
        "language_breakdown": dict(sorted(language_counts.items())),
        "intent_breakdown": dict(sorted(intent_counts.items())),
        "clean_intent_breakdown": dict(sorted(clean_intent_counts.items())),
        "noise_breakdown": dict(sorted(noise_counts.items())),
        "error_count": len(errors),
        "errors": errors,
        "suggestions": [asdict(rec) for rec in records],
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "suggestion",
                "language",
                "locales",
                "intent",
                "status",
                "noise_reason",
                "is_question",
                "archetypes",
                "seed_hits",
                "matched_seeds",
            ]
        )
        for rec in records:
            writer.writerow(
                [
                    neutralize_csv_cell(rec.suggestion),
                    neutralize_csv_cell(rec.language),
                    neutralize_csv_cell(", ".join(rec.locales)),
                    neutralize_csv_cell(rec.intent),
                    "clean" if rec.noise_reason is None else "noise",
                    neutralize_csv_cell(rec.noise_reason or ""),
                    "yes" if rec.is_question else "no",
                    neutralize_csv_cell(", ".join(rec.archetypes)),
                    str(len(rec.matched_seeds)),
                    neutralize_csv_cell(" | ".join(rec.matched_seeds)),
                ]
            )

    return json_path, csv_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse and validate command-line arguments for the GridCarta SEO probe.

    Args:
        argv: Optional argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Validated ``argparse.Namespace`` with ``output_dir``, ``delay``,
        ``timeout``, and ``languages``.
    """
    parser = argparse.ArgumentParser(
        description="Collect EN/DE/FR Google Autocomplete suggestions for GridCarta discovery."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/02-gridcarta-grid"),
        help="Output directory for gitignored JSON/CSV results (default: data/02-gridcarta-grid).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY_SECONDS,
        help="Delay in seconds between consecutive autocomplete requests (default: 0.30).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="HTTP request timeout in seconds (default: 10.0).",
    )
    parser.add_argument(
        "--languages",
        nargs="+",
        choices=SUPPORTED_LANGUAGES,
        default=list(SUPPORTED_LANGUAGES),
        help="Subset of seed languages to query (default: de en fr).",
    )
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a finite number greater than 0.")
    if not math.isfinite(args.delay) or args.delay < 0:
        parser.error("--delay must be a finite number greater than or equal to 0.")
    return args


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for the GridCarta trilingual SEO autocomplete probe.

    Args:
        argv: Optional argument list passed to ``parse_args``.

    Returns:
        Exit status ``0`` when at least one suggestion is collected, else ``1``.
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = parse_args(argv)
    selected_langs = set(args.languages)
    active_seeds = tuple(seed for seed in DEFAULT_SEEDS if seed.language in selected_langs)
    fetcher = GoogleSuggestFetcher(timeout=args.timeout)
    logger.info(
        "Running trilingual GridCarta autocomplete probe across %d seeds (%s)...",
        len(active_seeds),
        ",".join(sorted(selected_langs)),
    )
    records, errors = run_probe(active_seeds, fetcher=fetcher, delay_seconds=args.delay)
    json_path, csv_path = write_outputs(
        records=records,
        errors=errors,
        output_dir=args.output_dir,
        seed_count=len(active_seeds),
    )
    clean_total = sum(1 for rec in records if rec.noise_reason is None)
    logger.info(
        "Collected %d unique suggestions (%d clean, %d noise, %d errors). Wrote %s and %s.",
        len(records),
        clean_total,
        len(records) - clean_total,
        len(errors),
        json_path,
        csv_path,
    )
    return 0 if records else 1


if __name__ == "__main__":
    raise SystemExit(main())
