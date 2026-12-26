"""Compare saved CycloneDX and SPDX JSON component inventories locally.

Only explicit package URLs and recorded metadata/relationships are compared.
No vulnerability analysis, downloads, scanner execution, legal interpretation,
or gates. Identifiers and arbitrary source strings are withheld by default.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, NoReturn, Optional, Sequence
from urllib.parse import unquote_to_bytes

MAX_BYTES = 16 * 1024 * 1024
MAX_COMPONENTS = 20_000
MAX_EDGES = 100_000
MAX_COLLECTION = 512
MAX_DETAILS = 2_000
MAX_POSITIONS = 8
MAX_LICENSE_DETAIL = 20
MAX_STRUCTURE = 600_000
MAX_DEPTH = 128
_CDX_VERSIONS = {"1.2", "1.3", "1.4", "1.5", "1.6", "1.7"}
_SPDX_VERSIONS = {"SPDX-2.2", "SPDX-2.3"}
_PURL_TYPE = re.compile(r"[a-z][a-z0-9.+-]{0,63}\Z")
_QUALIFIER = re.compile(r"[a-z][a-z0-9._-]{0,63}\Z")
_TOKEN = re.compile(r"(?:[A-Za-z0-9._~+:-]|%[0-9A-F]{2})+\Z")
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_SPDX_REF = re.compile(r"SPDXRef-[A-Za-z0-9.-]{1,250}\Z")
_LOCAL_TOKEN = re.compile(r"[A-Za-z0-9@._:/+,~%=-]{1,200}\Z")
_SCOPE = {"required", "optional", "excluded"}
# Fixed public PURL type vocabulary for default ecosystem counts; arbitrary
# type strings never become public report labels.
_PUBLIC_TYPES = frozenset(("npm", "pypi", "maven", "golang", "cargo", "nuget", "gem", "composer",
                           "apk", "deb", "rpm", "oci", "docker", "github", "bitbucket", "generic",
                           "conan", "conda", "swift", "pub", "cocoapods", "hackage", "hex", "cran", "opam",
                           "nix", "julia", "alpine"))
_ECOSYSTEM_NOTE = ("A PURL type present in only one recorded inventory may reflect generator scope or extraction "
                   "differences, not proof that the ecosystem was added to or removed from the product.")
_REL_DIRECT = {"DEPENDS_ON": ("direct", False), "DEPENDENCY_OF": ("direct", True),
               "BUILD_DEPENDENCY_OF": ("build", True), "DEV_DEPENDENCY_OF": ("development", True),
               "RUNTIME_DEPENDENCY_OF": ("runtime", True), "OPTIONAL_DEPENDENCY_OF": ("optional", True),
               "PROVIDED_DEPENDENCY_OF": ("provided", True), "TEST_DEPENDENCY_OF": ("test", True)}
_INVENTORY_NOTE = ("Only recorded inventory components with explicit matching version-free PURLs are paired. "
                   "Added/removed are observations in these documents, not proof of installation, deletion or remediation. "
                   "Actual inventory scope and generator completeness are unverified.")
_LICENSE_NOTE = ("License fields are producer assertions. Exact-ID policy results are advisory, not legal "
                 "interpretation or license compliance. Compound, custom, ambiguous and unknown evidence is inconclusive.")
_GRAPH_NOTE = ("Only supported explicitly recorded outgoing edges are compared; an undocumented dependency "
               "is unknown, not absent. No transitive or runtime inference is made.")
_PRIVACY_NOTE = ("Raw document identifiers, URLs, qualifiers, references, paths and arbitrary metadata are withheld. "
                 "Counts and record positions can still be sensitive; review before sharing.")

# Frozen factual SPDX license-ID vocabulary, version 3.27.0 (active IDs only).
# Source: https://github.com/spdx/license-list-data/tree/v3.27.0/json
# Extracted at development time from the installed packaging SPDX ID dataset.
# No packaging runtime dependency. Deprecated identifiers and exceptions are not
# accepted as exact policy IDs. This is a vocabulary, not license/legal advice.
_LICENSE_IDS = frozenset("""
0BSD 3D-Slicer-1.0 AAL ADSL AFL-1.1 AFL-1.2 AFL-2.0 AFL-2.1 AFL-3.0 AGPL-1.0-only AGPL-1.0-or-later
AGPL-3.0-only AGPL-3.0-or-later AMD-newlib AMDPLPA AML AML-glslang AMPAS ANTLR-PD ANTLR-PD-fallback
APAFML APL-1.0 APSL-1.0 APSL-1.1 APSL-1.2 APSL-2.0 ASWF-Digital-Assets-1.0 ASWF-Digital-Assets-1.1
Abstyles AdaCore-doc Adobe-2006 Adobe-Display-PostScript Adobe-Glyph Adobe-Utopia Afmparse Aladdin
Apache-1.0 Apache-1.1 Apache-2.0 App-s2p Arphic-1999 Artistic-1.0 Artistic-1.0-Perl Artistic-1.0-cl8
Artistic-2.0 Artistic-dist Aspell-RU BSD-1-Clause BSD-2-Clause BSD-2-Clause-Darwin BSD-2-Clause-
Patent BSD-2-Clause-Views BSD-2-Clause-first-lines BSD-2-Clause-pkgconf-disclaimer BSD-3-Clause
BSD-3-Clause-Attribution BSD-3-Clause-Clear BSD-3-Clause-HP BSD-3-Clause-LBNL BSD-3-Clause-
Modification BSD-3-Clause-No-Military-License BSD-3-Clause-No-Nuclear-License BSD-3-Clause-No-
Nuclear-License-2014 BSD-3-Clause-No-Nuclear-Warranty BSD-3-Clause-Open-MPI BSD-3-Clause-Sun
BSD-3-Clause-acpica BSD-3-Clause-flex BSD-4-Clause BSD-4-Clause-Shortened BSD-4-Clause-UC
BSD-4.3RENO BSD-4.3TAHOE BSD-Advertising-Acknowledgement BSD-Attribution-HPND-disclaimer BSD-
Inferno-Nettverk BSD-Protection BSD-Source-Code BSD-Source-beginning-file BSD-Systemics BSD-
Systemics-W3Works BSL-1.0 BUSL-1.1 Baekmuk Bahyph Barr Beerware BitTorrent-1.0 BitTorrent-1.1
Bitstream-Charter Bitstream-Vera BlueOak-1.0.0 Boehm-GC Boehm-GC-without-fee Borceux Brian-
Gladman-2-Clause Brian-Gladman-3-Clause C-UDA-1.0 CAL-1.0 CAL-1.0-Combined-Work-Exception CATOSL-1.1
CC-BY-1.0 CC-BY-2.0 CC-BY-2.5 CC-BY-2.5-AU CC-BY-3.0 CC-BY-3.0-AT CC-BY-3.0-AU CC-BY-3.0-DE CC-
BY-3.0-IGO CC-BY-3.0-NL CC-BY-3.0-US CC-BY-4.0 CC-BY-NC-1.0 CC-BY-NC-2.0 CC-BY-NC-2.5 CC-BY-NC-3.0
CC-BY-NC-3.0-DE CC-BY-NC-4.0 CC-BY-NC-ND-1.0 CC-BY-NC-ND-2.0 CC-BY-NC-ND-2.5 CC-BY-NC-ND-3.0 CC-BY-
NC-ND-3.0-DE CC-BY-NC-ND-3.0-IGO CC-BY-NC-ND-4.0 CC-BY-NC-SA-1.0 CC-BY-NC-SA-2.0 CC-BY-NC-SA-2.0-DE
CC-BY-NC-SA-2.0-FR CC-BY-NC-SA-2.0-UK CC-BY-NC-SA-2.5 CC-BY-NC-SA-3.0 CC-BY-NC-SA-3.0-DE CC-BY-NC-
SA-3.0-IGO CC-BY-NC-SA-4.0 CC-BY-ND-1.0 CC-BY-ND-2.0 CC-BY-ND-2.5 CC-BY-ND-3.0 CC-BY-ND-3.0-DE CC-
BY-ND-4.0 CC-BY-SA-1.0 CC-BY-SA-2.0 CC-BY-SA-2.0-UK CC-BY-SA-2.1-JP CC-BY-SA-2.5 CC-BY-SA-3.0 CC-BY-
SA-3.0-AT CC-BY-SA-3.0-DE CC-BY-SA-3.0-IGO CC-BY-SA-4.0 CC-PDDC CC-PDM-1.0 CC-SA-1.0 CC0-1.0
CDDL-1.0 CDDL-1.1 CDL-1.0 CDLA-Permissive-1.0 CDLA-Permissive-2.0 CDLA-Sharing-1.0 CECILL-1.0
CECILL-1.1 CECILL-2.0 CECILL-2.1 CECILL-B CECILL-C CERN-OHL-1.1 CERN-OHL-1.2 CERN-OHL-P-2.0 CERN-
OHL-S-2.0 CERN-OHL-W-2.0 CFITSIO CMU-Mach CMU-Mach-nodoc CNRI-Jython CNRI-Python CNRI-Python-GPL-
Compatible COIL-1.0 CPAL-1.0 CPL-1.0 CPOL-1.02 CUA-OPL-1.0 Caldera Caldera-no-preamble Catharon
ClArtistic Clips Community-Spec-1.0 Condor-1.1 Cornell-Lossless-JPEG Cronyx Crossword CryptoSwift
CrystalStacker Cube D-FSL-1.0 DEC-3-Clause DL-DE-BY-2.0 DL-DE-ZERO-2.0 DOC DRL-1.0 DRL-1.1 DSDP
DocBook-DTD DocBook-Schema DocBook-Stylesheet DocBook-XML Dotseqn ECL-1.0 ECL-2.0 EFL-1.0 EFL-2.0
EPICS EPL-1.0 EPL-2.0 EUDatagrid EUPL-1.0 EUPL-1.1 EUPL-1.2 Elastic-2.0 Entessa ErlPL-1.1 Eurosym
FBM FDK-AAC FSFAP FSFAP-no-warranty-disclaimer FSFUL FSFULLR FSFULLRSD FSFULLRWD FSL-1.1-ALv2
FSL-1.1-MIT FTL Fair Ferguson-Twofish Frameworx-1.0 FreeBSD-DOC FreeImage Furuseth GCR-docs GD
GFDL-1.1-invariants-only GFDL-1.1-invariants-or-later GFDL-1.1-no-invariants-only GFDL-1.1-no-
invariants-or-later GFDL-1.1-only GFDL-1.1-or-later GFDL-1.2-invariants-only GFDL-1.2-invariants-or-
later GFDL-1.2-no-invariants-only GFDL-1.2-no-invariants-or-later GFDL-1.2-only GFDL-1.2-or-later
GFDL-1.3-invariants-only GFDL-1.3-invariants-or-later GFDL-1.3-no-invariants-only GFDL-1.3-no-
invariants-or-later GFDL-1.3-only GFDL-1.3-or-later GL2PS GLWTPL GPL-1.0-only GPL-1.0-or-later
GPL-2.0-only GPL-2.0-or-later GPL-3.0-only GPL-3.0-or-later Game-Programming-Gems Giftware Glide
Glulxe Graphics-Gems Gutmann HDF5 HIDAPI HP-1986 HP-1989 HPND HPND-DEC HPND-Fenneberg-Livingston
HPND-INRIA-IMAG HPND-Intel HPND-Kevlin-Henney HPND-MIT-disclaimer HPND-Markus-Kuhn HPND-Netrek HPND-
Pbmplus HPND-UC HPND-UC-export-US HPND-doc HPND-doc-sell HPND-export-US HPND-export-US-
acknowledgement HPND-export-US-modify HPND-export2-US HPND-merchantability-variant HPND-sell-MIT-
disclaimer-xserver HPND-sell-regexpr HPND-sell-variant HPND-sell-variant-MIT-disclaimer HPND-sell-
variant-MIT-disclaimer-rev HTMLTIDY HaskellReport Hippocratic-2.1 IBM-pibs ICU IEC-Code-Components-
EULA IJG IJG-short IPA IPL-1.0 ISC ISC-Veillard ImageMagick Imlib2 Info-ZIP Inner-Net-2.0 InnoSetup
Intel Intel-ACPI Interbase-1.0 JPL-image JPNIC JSON Jam JasPer-2.0 Kastrup Kazlib Knuth-CTAN LAL-1.2
LAL-1.3 LGPL-2.0-only LGPL-2.0-or-later LGPL-2.1-only LGPL-2.1-or-later LGPL-3.0-only LGPL-3.0-or-
later LGPLLR LOOP LPD-document LPL-1.0 LPL-1.02 LPPL-1.0 LPPL-1.1 LPPL-1.2 LPPL-1.3a LPPL-1.3c LZMA-
SDK-9.11-to-9.20 LZMA-SDK-9.22 Latex2e Latex2e-translated-notice Leptonica LiLiQ-P-1.1 LiLiQ-R-1.1
LiLiQ-Rplus-1.1 Libpng Linux-OpenIB Linux-man-pages-1-para Linux-man-pages-copyleft Linux-man-pages-
copyleft-2-para Linux-man-pages-copyleft-var Lucida-Bitmap-Fonts MIPS MIT MIT-0 MIT-CMU MIT-Click
MIT-Festival MIT-Khronos-old MIT-Modern-Variant MIT-Wu MIT-advertising MIT-enna MIT-feh MIT-open-
group MIT-testregex MITNFA MMIXware MPEG-SSG MPL-1.0 MPL-1.1 MPL-2.0 MPL-2.0-no-copyleft-exception
MS-LPL MS-PL MS-RL MTLL Mackerras-3-Clause Mackerras-3-Clause-acknowledgment MakeIndex Martin-
Birgmeier McPhee-slideshow Minpack MirOS Motosoto MulanPSL-1.0 MulanPSL-2.0 Multics Mup NAIST-2003
NASA-1.3 NBPL-1.0 NCBI-PD NCGL-UK-2.0 NCL NCSA NGPL NICTA-1.0 NIST-PD NIST-PD-fallback NIST-Software
NLOD-1.0 NLOD-2.0 NLPL NOSL NPL-1.0 NPL-1.1 NPOSL-3.0 NRL NTIA-PD NTP NTP-0 Naumen NetCDF Newsletr
Nokia Noweb O-UDA-1.0 OAR OCCT-PL OCLC-2.0 ODC-By-1.0 ODbL-1.0 OFFIS OFL-1.0 OFL-1.0-RFN OFL-1.0-no-
RFN OFL-1.1 OFL-1.1-RFN OFL-1.1-no-RFN OGC-1.0 OGDL-Taiwan-1.0 OGL-Canada-2.0 OGL-UK-1.0 OGL-UK-2.0
OGL-UK-3.0 OGTSL OLDAP-1.1 OLDAP-1.2 OLDAP-1.3 OLDAP-1.4 OLDAP-2.0 OLDAP-2.0.1 OLDAP-2.1 OLDAP-2.2
OLDAP-2.2.1 OLDAP-2.2.2 OLDAP-2.3 OLDAP-2.4 OLDAP-2.5 OLDAP-2.6 OLDAP-2.7 OLDAP-2.8 OLFL-1.3 OML
OPL-1.0 OPL-UK-3.0 OPUBL-1.0 OSET-PL-2.1 OSL-1.0 OSL-1.1 OSL-2.0 OSL-2.1 OSL-3.0 OpenPBS-2.3 OpenSSL
OpenSSL-standalone OpenVision PADL PDDL-1.0 PHP-3.0 PHP-3.01 PPL PSF-2.0 Parity-6.0.0 Parity-7.0.0
Pixar Plexus PolyForm-Noncommercial-1.0.0 PolyForm-Small-Business-1.0.0 PostgreSQL Python-2.0
Python-2.0.1 QPL-1.0 QPL-1.0-INRIA-2004 Qhull RHeCos-1.1 RPL-1.1 RPL-1.5 RPSL-1.0 RSA-MD RSCPL Rdisc
Ruby Ruby-pty SAX-PD SAX-PD-2.0 SCEA SGI-B-1.0 SGI-B-1.1 SGI-B-2.0 SGI-OpenGL SGP4 SHL-0.5 SHL-0.51
SISSL SISSL-1.2 SL SMAIL-GPL SMLNJ SMPPL SNIA SOFA SPL-1.0 SSH-OpenSSH SSH-short SSLeay-standalone
SSPL-1.0 SUL-1.0 SWL Saxpath SchemeReport Sendmail Sendmail-8.23 Sendmail-Open-Source-1.1 SimPL-2.0
Sleepycat Soundex Spencer-86 Spencer-94 Spencer-99 SugarCRM-1.1.3 Sun-PPP Sun-PPP-2000 SunPro
Symlinks TAPR-OHL-1.0 TCL TCP-wrappers TGPPL-1.0 TMate TORQUE-1.1 TOSL TPDL TPL-1.0 TTWL TTYP0 TU-
Berlin-1.0 TU-Berlin-2.0 TermReadKey ThirdEye TrustedQSL UCAR UCL-1.0 UMich-Merit UPL-1.0 URT-RLE
Ubuntu-font-1.0 Unicode-3.0 Unicode-DFS-2015 Unicode-DFS-2016 Unicode-TOU UnixCrypt Unlicense
Unlicense-libtelnet Unlicense-libwhirlpool VOSTROM VSL-1.0 Vim W3C W3C-19980720 W3C-20150513 WTFPL
Watcom-1.0 Widget-Workshop Wsuipa X11 X11-distribute-modifications-variant X11-swapped XFree86-1.1
XSkat Xdebug-1.03 Xerox Xfig Xnet YPL-1.0 YPL-1.1 ZPL-1.1 ZPL-2.0 ZPL-2.1 Zed Zeeff Zend-2.0
Zimbra-1.3 Zimbra-1.4 Zlib any-OSI any-OSI-perl-modules bcrypt-Solar-Designer blessing bzip2-1.0.6
check-cvs checkmk copyleft-next-0.3.0 copyleft-next-0.3.1 curl cve-tou diffmark dtoa dvipdfm eGenix
etalab-2.0 fwlw gSOAP-1.3b generic-xts gnuplot gtkbook hdparm iMatix jove libpng-1.6.35 libpng-2.0
libselinux-1.0 libtiff libutil-David-Nugent lsof magaz mailprio man2html metamail mpi-permissive
mpich2 mplus ngrep pkgconf pnmstitch psfrag psutils python-ldap radvd snprintf softSurfer ssh-
keyscan swrule threeparttable ulem w3m wwl xinetd xkeyboard-config-Zinoviev xlock xpp xzoom zlib-
acknowledgement
""".split())


class SBOMError(ValueError):
    """A privacy-safe diagnostic, never containing raw source text."""


class IdentityError(ValueError):
    """Missing, invalid or contradictory identity evidence."""


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SBOMError("Expected an SBOM JSON object.")
    return value


def _list(value: Any, cap: int) -> list[Any]:
    if not isinstance(value, list):
        raise SBOMError("Expected an SBOM JSON array.")
    if len(value) > cap:
        raise SBOMError("SBOM collection exceeds the supported bound.")
    return value


def _optional_list(value: Any, cap: int) -> list[Any]:
    return [] if value is None else _list(value, cap)


def _str(value: Any, cap: int = 1024) -> str:
    if not isinstance(value, str) or not value or len(value) > cap or value != value.strip():
        raise IdentityError()
    if any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in value):
        raise IdentityError()
    return value


def _optional_str(value: Any, cap: int = 1024) -> Optional[str]:
    return None if value is None or value == "" else _str(value, cap)


def _canonical_token(token: str, *, path_segment: bool = False) -> str:
    # Intentionally strict lexical subset of PURL. Require uppercase percent
    # escapes and no encoded unreserved ASCII characters; don't repair/coalesce
    # noncanonical spelling or guess ecosystem-specific normalization.
    if not _TOKEN.fullmatch(token):
        raise IdentityError()
    for match in re.finditer(r"%([0-9A-F]{2})", token):
        if chr(int(match[1], 16)) in _UNRESERVED:
            raise IdentityError()
    try:
        decoded = unquote_to_bytes(token).decode("utf-8")
    except UnicodeDecodeError:
        raise IdentityError() from None
    _str(decoded, 1024)
    if path_segment and ("/" in decoded or "\\" in decoded or decoded in (".", "..")):
        raise IdentityError()
    return decoded


@dataclass(frozen=True)
class Purl:
    identity: str
    type: str
    coordinate: str
    version: Optional[str]
    qualifier_count: int
    subpath_present: bool


def parse_purl(value: Any, reported_version: Any = None) -> Purl:
    """Accept a conservative canonical-shaped PURL subset; retain all qualifiers.

    Package type registration and ecosystem-specific semantic normalization
    are not verified. Exact raw canonical-shaped identity is the join key.
    Contradictory explicit versions are rejected rather than guessed.
    """
    raw = _str(value, 2048)
    if not raw.startswith("pkg:") or raw.count("#") > 1 or raw.count("?") > 1:
        raise IdentityError()
    main, fragment, subpath = raw.partition("#")
    main, question, qualifiers = main.partition("?")
    path, version_separator, encoded_version = main.partition("@")
    # A raw '@' in namespace/name is not canonical; scopes must be encoded.
    if "@" in encoded_version or "/" not in path[4:]:
        raise IdentityError()
    type_name, components = path[4:].split("/", 1)
    if not _PURL_TYPE.fullmatch(type_name):
        raise IdentityError()
    segments = components.split("/")
    if len(segments) > 32:
        raise IdentityError()
    decoded_segments = [_canonical_token(segment, path_segment=True) for segment in segments]
    if type_name == "pypi":
        # PEP-style canonical name is lowercase and separator-normalized.
        if len(segments) != 1 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", decoded_segments[0]):
            raise IdentityError()
    if type_name == "npm":
        if len(segments) > 2 or (len(segments) == 2 and not decoded_segments[0].startswith("@")):
            raise IdentityError()
        if any(segment != segment.lower() for segment in decoded_segments):
            raise IdentityError()
    purl_version = _canonical_token(encoded_version) if version_separator else None
    field_version = _optional_str(reported_version, 240)
    if field_version is not None and purl_version is not None and field_version != purl_version:
        raise IdentityError()
    qualifier_keys = []
    if question:
        # Canonical qualifiers are unique, sorted lowercase keys, nonempty values.
        for item in qualifiers.split("&"):
            key, marker, encoded_value = item.partition("=")
            if not marker or not _QUALIFIER.fullmatch(key):
                raise IdentityError()
            _canonical_token(encoded_value)
            qualifier_keys.append(key)
        if len(qualifier_keys) > 32 or qualifier_keys != sorted(set(qualifier_keys)):
            raise IdentityError()
    if fragment:
        parts = subpath.split("/")
        if len(parts) > 64:
            raise IdentityError()
        for part in parts:
            _canonical_token(part, path_segment=True)
    return Purl(path + question + qualifiers + fragment + subpath, type_name, "/".join(decoded_segments),
                field_version if field_version is not None else purl_version, len(qualifier_keys), bool(fragment))


@dataclass(frozen=True)
class LicenseEvidence:
    state: str
    ids: tuple[str, ...] = ()
    # Internal equality evidence only. Arbitrary expressions/names never printed.
    token: tuple[str, ...] = ()


def _single_license(value: Any) -> LicenseEvidence:
    if value is None or value == "":
        return LicenseEvidence("not_recorded")
    if not isinstance(value, str) or len(value) > 4096 or any(unicodedata.category(c) in {"Cc", "Cf", "Cs"}
                                                           for c in value):
        return LicenseEvidence("unknown")
    if value in _LICENSE_IDS:
        return LicenseEvidence("exact_id", (value,), (value,))
    if value == "NOASSERTION":
        return LicenseEvidence("noassertion", (), (value,))
    if value == "NONE":
        return LicenseEvidence("none_reported", (), (value,))
    if (re.search(r"\b(?:AND|OR|WITH)\b", value) or "(" in value or ")" in value or value.endswith("+")):
        return LicenseEvidence("compound_or_expression", (), (value,))
    # Custom IDs, names and deprecated/unknown IDs are not policy identifiers.
    return LicenseEvidence("unknown", (), (value,))


def _cdx_license(value: Any) -> LicenseEvidence:
    entries = _optional_list(value, MAX_COLLECTION)
    if not entries:
        return LicenseEvidence("not_recorded")
    evidence = []
    for raw in entries:
        entry = _object(raw)
        if "license" in entry and "expression" in entry:
            evidence.append(LicenseEvidence("unknown"))
        elif "expression" in entry:
            evidence.append(_single_license(entry["expression"]))
        elif "license" in entry:
            license_row = _object(entry["license"])
            if "id" in license_row:
                evidence.append(_single_license(license_row["id"]))
            else:
                # License name is not an SPDX identifier, even if it spells MIT.
                name = license_row.get("name")
                evidence.append(LicenseEvidence("unknown", (),
                                                 (name,) if isinstance(name, str) and len(name) <= 4096 else ()))
        else:
            evidence.append(LicenseEvidence("unknown"))
    if len(evidence) == 1:
        return evidence[0]
    return LicenseEvidence("multiple_or_ambiguous", tuple(sorted({i for e in evidence for i in e.ids})),
                           tuple(sorted(t for e in evidence for t in e.token)))


@dataclass
class Component:
    position: int
    local_id: Optional[str]
    purl: Optional[Purl]
    identity_issue: Optional[str]
    role: str
    scope: Optional[str]
    licenses: dict[str, LicenseEvidence]


@dataclass
class SBOM:
    format: str
    version: str
    components: list[Component] = field(default_factory=list)
    issues: Counter[str] = field(default_factory=Counter)
    # Outgoing direct/typed reported edges by local record position. A missing
    # adjacency is unknown; explicit CDX empty dependsOn is recorded.
    edges: dict[int, set[tuple[int, str]]] = field(default_factory=dict)
    incomplete_edges: set[int] = field(default_factory=set)
    inventory_recorded: bool = False
    graph_recorded: bool = False

    def add(self, component: Component) -> None:
        if len(self.components) >= MAX_COMPONENTS:
            raise SBOMError("SBOM component count exceeds the supported bound.")
        self.components.append(component)
        if component.identity_issue:
            self.issues[component.identity_issue] += 1


def _purl_result(value: Any, version: Any) -> tuple[Optional[Purl], Optional[str]]:
    if value is None or value == "":
        return None, "purl_not_recorded"
    try:
        return parse_purl(value, version), None
    except IdentityError:
        return None, "unsupported_or_contradictory_purl"


def _local_id(value: Any, spdx: bool = False) -> Optional[str]:
    try:
        token = _optional_str(value)
    except IdentityError:
        return None
    if spdx and (not token or not _SPDX_REF.fullmatch(token)):
        return None
    return token


def _id_index(bom: SBOM, reserved: Optional[set[str]] = None) -> dict[str, int]:
    # Local references never match across documents. Duplicate IDs make both
    # affected component records unavailable even if their PURLs differ.
    groups: dict[str, list[Component]] = defaultdict(list)
    for component in bom.components:
        if component.local_id is not None:
            groups[component.local_id].append(component)
    index = {}
    for key, values in groups.items():
        if len(values) != 1 or (reserved is not None and key in reserved):
            for component in values:
                component.identity_issue = "duplicate_local_reference"
                component.purl = None
                bom.incomplete_edges.add(component.position)
            bom.issues["duplicate_local_reference"] += len(values)
        else:
            index[key] = values[0].position
    return index


def _cdx_component(bom: SBOM, row: dict[str, Any], role: str) -> None:
    purl, error = _purl_result(row.get("purl"), row.get("version"))
    local = _local_id(row.get("bom-ref"))
    if row.get("bom-ref") is not None and local is None:
        purl, error = None, "invalid_local_reference"
    scope = row.get("scope")
    known_scope = scope if isinstance(scope, str) and scope in _SCOPE else None
    if scope is not None and known_scope is None:
        bom.issues["unsupported_scope_value"] += 1
    bom.add(Component(len(bom.components) + 1, local, purl, error, role, known_scope,
                      {"reported": _cdx_license(row.get("licenses"))}))


def _cdx(data: dict[str, Any]) -> SBOM:
    version = data.get("specVersion")
    if data.get("bomFormat") != "CycloneDX" or not isinstance(version, str) or version not in _CDX_VERSIONS:
        raise SBOMError("Expected supported CycloneDX JSON (1.2 through 1.7).")
    bom = SBOM("cyclonedx", version)
    root = data.get("metadata")
    root_component = _object(root).get("component") if root is not None else None
    roots = []
    if root_component is not None:
        roots.append((_object(root_component), "subject", 1))
    components = data.get("components")
    if components is not None:
        bom.inventory_recorded = True
        roots.extend((_object(c), "listed", 1) for c in _list(components, MAX_COMPONENTS))
    elif root_component is not None:
        bom.issues["component_array_not_recorded"] += 1
    else:
        bom.issues["component_array_not_recorded"] += 1
    # Preorder source positions through metadata.component then top-level/nested
    # components. Nested composition is never treated as dependency evidence.
    stack = list(reversed(roots))
    while stack:
        row, role, depth = stack.pop()
        if depth > 64:
            raise SBOMError("Component nesting exceeds the supported bound.")
        _cdx_component(bom, row, role)
        children = _optional_list(row.get("components"), MAX_COMPONENTS)
        stack.extend((_object(c), "listed", depth + 1) for c in reversed(children))
        if len(stack) + len(bom.components) > MAX_COMPONENTS:
            raise SBOMError("SBOM component count exceeds the supported bound.")
    if root_component is not None and _object(root_component).get("components") is not None:
        # The nested inventory is explicitly present even if top-level is absent.
        bom.inventory_recorded = True
    # Service IDs must not accidentally match component-local references.
    reserved: set[str] = set()
    pending = list(_optional_list(data.get("services"), MAX_COMPONENTS))
    service_count = 0
    while pending:
        svc = _object(pending.pop())
        service_count += 1
        if service_count > MAX_COMPONENTS:
            raise SBOMError("Too many service records.")
        token = _local_id(svc.get("bom-ref"))
        if token:
            reserved.add(token)
        pending.extend(_optional_list(svc.get("services"), MAX_COMPONENTS))
    index = _id_index(bom, reserved)
    dependencies = data.get("dependencies")
    if dependencies is None:
        return bom
    bom.graph_recorded = True
    seen_rows = set()
    edge_count = 0
    for raw in _list(dependencies, MAX_COMPONENTS):
        row = _object(raw)
        ref = _local_id(row.get("ref"))
        if ref is None or ref not in index:
            bom.issues["unresolved_dependency_source"] += 1
            continue
        origin = index[ref]
        if origin in seen_rows:
            bom.issues["duplicate_dependency_source"] += 1
            bom.incomplete_edges.add(origin)
            continue
        seen_rows.add(origin)
        if row.get("dependsOn") is None:
            bom.incomplete_edges.add(origin)
            bom.issues["outgoing_dependencies_not_recorded"] += 1
            continue
        values = _list(row["dependsOn"], MAX_EDGES)
        edge_count += len(values)
        if edge_count > MAX_EDGES:
            raise SBOMError("SBOM dependency edge count exceeds the supported bound.")
        edges = bom.edges.setdefault(origin, set())
        for value in values:
            target = _local_id(value)
            if target is None or target not in index:
                bom.incomplete_edges.add(origin)
                bom.issues["unresolved_dependency_target"] += 1
            else:
                edges.add((index[target], "direct"))
    return bom


def _spdx_purl(row: dict[str, Any]) -> tuple[Optional[Purl], Optional[str]]:
    values = []
    for raw in _optional_list(row.get("externalRefs"), MAX_COLLECTION):
        ref = _object(raw)
        if ref.get("referenceType") == "purl":
            if ref.get("referenceCategory") != "PACKAGE-MANAGER":
                return None, "invalid_purl_reference_category"
            values.append(ref.get("referenceLocator"))
    if len(values) > 1:
        return None, "ambiguous_purl_references"
    return _purl_result(values[0] if values else None, row.get("versionInfo"))


def _spdx(data: dict[str, Any]) -> SBOM:
    version = data.get("spdxVersion")
    if not isinstance(version, str) or version not in _SPDX_VERSIONS:
        raise SBOMError("Expected SPDX-2.2 or SPDX-2.3 JSON.")
    bom = SBOM("spdx", version)
    document_id = _local_id(data.get("SPDXID"), True)
    if document_id is None:
        bom.issues["document_id_not_recorded"] += 1
    declared_subjects = set()
    for value in _optional_list(data.get("documentDescribes"), MAX_COMPONENTS):
        identifier = _local_id(value, True)
        if identifier is not None:
            declared_subjects.add(identifier)
    relationships = data.get("relationships")
    if relationships is not None:
        bom.graph_recorded = True
    relations = _optional_list(relationships, MAX_EDGES)
    for raw in relations:
        row = _object(raw)
        if document_id is not None and row.get("relationshipType") == "DESCRIBES" and row.get("spdxElementId") == document_id:
            described = _local_id(row.get("relatedSpdxElement"), True)
            if described:
                declared_subjects.add(described)
        elif document_id is not None and row.get("relationshipType") == "DESCRIBED_BY" and row.get("relatedSpdxElement") == document_id:
            described = _local_id(row.get("spdxElementId"), True)
            if described:
                declared_subjects.add(described)
    packages = data.get("packages")
    if packages is None:
        bom.issues["package_array_not_recorded"] += 1
    else:
        bom.inventory_recorded = True
    for raw in _optional_list(packages, MAX_COMPONENTS):
        row = _object(raw)
        local = _local_id(row.get("SPDXID"), True)
        purl, problem = _spdx_purl(row)
        if local is None:
            purl, problem = None, "missing_or_invalid_spdx_id"
        bom.add(Component(len(bom.components) + 1, local, purl, problem,
                          "subject" if local in declared_subjects else "listed", None,
                          {"declared": _single_license(row.get("licenseDeclared")),
                           "concluded": _single_license(row.get("licenseConcluded"))}))
    reserved = {document_id} if document_id else set()
    for section in ("files", "snippets"):
        for raw in _optional_list(data.get(section), MAX_COMPONENTS):
            token = _local_id(_object(raw).get("SPDXID"), True)
            if token:
                reserved.add(token)
    index = _id_index(bom, reserved)
    for raw in relations:
        row = _object(raw)
        kind = row.get("relationshipType")
        if not isinstance(kind, str) or kind not in _REL_DIRECT:
            continue
        label, inverse = _REL_DIRECT[kind]
        a = _local_id(row.get("spdxElementId"), True)
        b = _local_id(row.get("relatedSpdxElement"), True)
        if inverse:
            a, b = b, a
        if a is None or a not in index:
            bom.issues["unresolved_dependency_source"] += 1
            # An unresolved external subject does not establish a package edge.
            continue
        origin = index[a]
        edges = bom.edges.setdefault(origin, set())
        if b is None or b not in index:
            bom.incomplete_edges.add(origin)
            bom.issues["unresolved_dependency_target"] += 1
        else:
            edges.add((index[b], label))
    return bom


def parse_sbom(data: Any, format: str = "auto") -> SBOM:
    root = _object(data)
    cdx, spdx = "bomFormat" in root, "spdxVersion" in root
    if cdx and spdx:
        raise SBOMError("Ambiguous SBOM format.")
    if format == "auto":
        format = "cyclonedx" if cdx else "spdx" if spdx else ""
    if format == "cyclonedx" and not spdx:
        return _cdx(root)
    if format == "spdx" and not cdx:
        return _spdx(root)
    raise SBOMError("Unsupported SBOM format.")


@dataclass(frozen=True)
class LicensePolicy:
    allow: frozenset[str]
    deny: frozenset[str]


def parse_policy(data: Any) -> LicensePolicy:
    """Exact known active SPDX IDs only; no expression or legal assessment."""
    root = _object(data)
    if set(root) != {"allow", "deny"}:
        raise SBOMError("License policy must have exactly allow and deny arrays.")
    groups = []
    for name in ("allow", "deny"):
        items = _list(root[name], len(_LICENSE_IDS))
        if any(not isinstance(item, str) or item not in _LICENSE_IDS for item in items):
            raise SBOMError("Policy entries must be exact known active SPDX license IDs.")
        values = frozenset(items)
        if len(values) != len(items):
            raise SBOMError("Duplicate policy ID.")
        groups.append(values)
    if groups[0] & groups[1]:
        raise SBOMError("Policy allow and deny lists overlap.")
    return LicensePolicy(groups[0], groups[1])


def _policy(evidence: LicenseEvidence, policy: Optional[LicensePolicy]) -> Optional[str]:
    if policy is None:
        return None
    if evidence.state != "exact_id":
        return "inconclusive"
    token = evidence.ids[0]
    if token in policy.deny:
        return "listed_deny"
    if token in policy.allow:
        return "listed_allow"
    return "not_listed"


def _identity_index(bom: SBOM) -> dict[str, list[Component]]:
    result: dict[str, list[Component]] = defaultdict(list)
    for component in bom.components:
        if component.purl is not None:
            result[component.purl.identity].append(component)
    return result


def _private(value: str) -> str:
    if (not _LOCAL_TOKEN.fullmatch(value) or value.startswith(("/", "~", ".")) or "://" in value or "::" in value
            or re.match(r"(?i)(?:[a-z]:/|(?:https?|ftp|file|mailto|ssh|data|s3|blob|pkg):)", value)
            or re.search(r"(?i)(?:gh[pousr]_|github_pat_|glpat-|xox[baprs]-|AKIA[A-Z0-9]{16})", value)):
        return "[withheld]"
    return value


def _license_view(evidence: LicenseEvidence, policy: Optional[LicensePolicy], show: bool) -> dict[str, Any]:
    out = {"state": evidence.state, "recognized_id_count": len(evidence.ids),
           "policy": _policy(evidence, policy)}
    if show:
        out["exact_ids"] = list(evidence.ids[:MAX_LICENSE_DETAIL])
        out["omitted_exact_ids"] = max(0, len(evidence.ids) - MAX_LICENSE_DETAIL)
    return out


def _component_view(row: Component, policy: Optional[LicensePolicy], show: bool) -> dict[str, Any]:
    out = {"position": row.position, "role": row.role, "version_recorded": row.purl is not None and row.purl.version is not None,
           "identity_recorded": row.purl is not None, "identity_issue": row.identity_issue,
           "scope": row.scope, "licenses": {role: _license_view(e, policy, show) for role, e in row.licenses.items()}}
    if show and row.purl is not None:
        out["package_type"] = row.purl.type
        out["coordinate"] = _private(row.purl.coordinate)
        out["version"] = _private(row.purl.version) if row.purl.version is not None else None
        out["qualifier_count"] = row.purl.qualifier_count
        out["subpath_present"] = row.purl.subpath_present
    return out


def _row_view(rows: list[Component], policy: Optional[LicensePolicy], show: bool) -> dict[str, Any]:
    return {"record_count": len(rows), "records": [_component_view(row, policy, show) for row in rows[:MAX_POSITIONS]],
            "omitted_records": max(0, len(rows) - MAX_POSITIONS)}


def _license_summary(bom: SBOM, policy: Optional[LicensePolicy], show: bool) -> dict[str, Any]:
    roles: dict[str, dict[str, Any]] = {}
    for component in bom.components:
        for role, evidence in component.licenses.items():
            summary = roles.setdefault(role, {"states": Counter(), "ids": Counter(), "policy": Counter()})
            summary["states"][evidence.state] += 1
            summary["ids"].update(evidence.ids)
            advisory = _policy(evidence, policy)
            if advisory is not None:
                summary["policy"][advisory] += 1
    result: dict[str, Any] = {}
    for role, summary in sorted(roles.items()):
        view = {"states": dict(sorted(summary["states"].items())),
                "recognized_distinct_ids": len(summary["ids"]),
                "recognized_id_observations": sum(summary["ids"].values()),
                "policy_advisory": dict(sorted(summary["policy"].items()))}
        if show:
            view["observations_by_spdx_id"] = dict(sorted(summary["ids"].items()))
        result[role] = view
    return result


def _license_delta(old: Component, new: Component, same_format: bool) -> dict[str, Any]:
    if not same_format:
        return {"status": "cross_format_roles_not_comparable"}
    roles = {}
    for role in sorted(old.licenses.keys() | new.licenses.keys()):
        a = old.licenses.get(role, LicenseEvidence("not_recorded"))
        b = new.licenses.get(role, LicenseEvidence("not_recorded"))
        transition = ("exact_to_unknown" if a.state == "exact_id" and b.state != "exact_id" else
                      "unknown_to_exact" if b.state == "exact_id" and a.state != "exact_id" else
                      "both_exact" if a.state == b.state == "exact_id" else "neither_exact")
        roles[role] = {"base_state": a.state, "candidate_state": b.state,
                       "exact_id_changed": a.ids != b.ids if a.state == b.state == "exact_id" else None,
                       "evidence_transition": transition, "recorded_metadata_changed": a != b}
    return {"status": "same_reported_roles", "roles": roles}


def _global_license_delta(base: SBOM, candidate: SBOM, same_format: bool, show: bool) -> dict[str, Any]:
    if not same_format:
        return {"status": "cross_format_roles_not_comparable"}
    def counts(doc: SBOM) -> dict[str, Counter[str]]:
        result: dict[str, Counter[str]] = defaultdict(Counter)
        for row in doc.components:
            for role, evidence in row.licenses.items():
                result[role].update(evidence.ids)
        return result
    left, right = counts(base), counts(candidate)
    roles = {}
    for role in sorted(left.keys() | right.keys()):
        a, b = left.get(role, Counter()), right.get(role, Counter())
        changed = sorted(k for k in a.keys() | b.keys() if a[k] != b[k])
        view: dict[str, Any] = {"ids_with_observation_count_change": len(changed),
                                "ids_observed_only_in_base": len(a.keys() - b.keys()),
                                "ids_observed_only_in_candidate": len(b.keys() - a.keys())}
        if show:
            view["changes_by_spdx_id"] = [{"id": k, "base_count": a[k], "candidate_count": b[k]} for k in changed]
        roles[role] = view
    return {"status": "recorded_license_observations", "roles": roles}


def _adjacency(bom: SBOM, source: Component, unique: dict[str, list[Component]]) -> Optional[dict[tuple[str, str], int]]:
    if source.position not in bom.edges or source.position in bom.incomplete_edges:
        return None
    rows = bom.components
    results = {}
    for endpoint, kind in bom.edges[source.position]:
        other = rows[endpoint - 1]
        if other.purl is None or len(unique[other.purl.identity]) != 1:
            return None
        results[(other.purl.identity, kind)] = endpoint
    return results


def _edge_delta(base: SBOM, candidate: SBOM, old: Component, new: Component,
                left: dict[str, list[Component]], right: dict[str, list[Component]]) -> dict[str, Any]:
    if base.format != candidate.format:
        return {"status": "cross_format_graph_not_compared"}
    a, b = _adjacency(base, old, left), _adjacency(candidate, new, right)
    if a is None or b is None:
        return {"status": "outgoing_evidence_unavailable"}
    if any(len(left.get(key, ())) > 1 or len(right.get(key, ())) > 1
           for key, _ in a.keys() | b.keys()):
        return {"status": "outgoing_evidence_unavailable"}
    removed = sorted(a.keys() - b.keys())
    added = sorted(b.keys() - a.keys())
    # Edges identify a stable package coordinate + relationship kind, not a version.
    # Versions changing do not by themselves create edges.
    return {"status": "recorded_outgoing_edges_compared", "base_recorded": len(a), "candidate_recorded": len(b),
            "only_in_base": len(removed), "only_in_candidate": len(added), "unchanged": len(a.keys() & b.keys()),
            "base_examples": [{"target_position": a[key], "kind": key[1]} for key in removed[:MAX_POSITIONS]],
            "candidate_examples": [{"target_position": b[key], "kind": key[1]} for key in added[:MAX_POSITIONS]]}


def _ecosystems(bom: SBOM) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for component in bom.components:
        if component.purl is None:
            key = "unidentified"
        else:
            key = component.purl.type if component.purl.type in _PUBLIC_TYPES else "other"
        counts[key] += 1
    return dict(sorted(counts.items()))


def _ecosystem_changes(base: SBOM, candidate: SBOM) -> dict[str, Any]:
    old, new = _ecosystems(base), _ecosystems(candidate)
    # The aggregate 'other' bucket hides arbitrary package type strings and
    # cannot establish the presence of an individual ecosystem.
    left = set(old) & _PUBLIC_TYPES
    right = set(new) & _PUBLIC_TYPES
    return {"base_record_counts": old, "candidate_record_counts": new,
            "types_observed_only_in_base": sorted(left - right),
            "types_observed_only_in_candidate": sorted(right - left),
            "interpretation": _ECOSYSTEM_NOTE}


def _summary(bom: SBOM, index: dict[str, list[Component]], policy: Optional[LicensePolicy], show: bool) -> dict[str, Any]:
    return {"format": bom.format, "spec_version": bom.version, "component_records": len(bom.components),
            "unique_purl_identities": sum(len(rows) == 1 for rows in index.values()),
            "ambiguous_purl_identities": sum(len(rows) > 1 for rows in index.values()),
            "unidentified_component_records": sum(row.purl is None for row in bom.components),
            "inventory_array_recorded": bom.inventory_recorded,
            "subject_records": sum(row.role == "subject" for row in bom.components),
            "import_limitations": dict(sorted(bom.issues.items())),
            "graph_array_recorded": bom.graph_recorded,
            "graph_sources_with_records": len(bom.edges),
            "graph_sources_incomplete": len(bom.incomplete_edges),
            "recorded_dependency_edges": sum(len(edges) for edges in bom.edges.values()),
            "explicit_scopes": dict(sorted(Counter(row.scope or "unknown" for row in bom.components).items())),
            "license_inventory": _license_summary(bom, policy, show),
            "purl_type_observations": _ecosystems(bom)}


def compare_sboms(base: SBOM, candidate: SBOM, policy: Optional[LicensePolicy] = None,
                  show_identifiers: bool = False) -> dict[str, Any]:
    left, right = _identity_index(base), _identity_index(candidate)
    same_format = base.format == candidate.format
    # Unknown components can conceal a counterpart to any unmatched identity.
    complete = (base.inventory_recorded and candidate.inventory_recorded and
                all(row.purl is not None for row in base.components + candidate.components))
    counts = Counter({k: 0 for k in ("added_observation", "removed_observation", "updated_version",
                                     "same_version", "version_unknown", "ambiguous_identity",
                                     "unmatched_incomplete_inventory", "unidentified_record")})
    graph: Counter[str] = Counter()
    scopes: Counter[str] = Counter()
    exact_license_changes: Counter[str] = Counter()
    evidence_transitions: dict[str, Counter[str]] = defaultdict(Counter)
    role_changes = 0
    changed_details: list[dict[str, Any]] = []
    same_details: list[dict[str, Any]] = []
    total_details = 0

    def retain(row: dict[str, Any]) -> None:
        nonlocal total_details
        total_details += 1
        stable = (row["status"] == "same_version" and
                  not row["recorded_role_changed"] and row["scope"]["status"] != "changed_explicit_scope" and
                  not any(v["recorded_metadata_changed"] for v in row["license_fields"].get("roles", {}).values()) and
                  not row["dependency_edges"].get("only_in_base") and
                  not row["dependency_edges"].get("only_in_candidate"))
        target = same_details if stable else changed_details
        if len(target) < MAX_DETAILS:
            target.append(row)

    # Sort by source positions, not raw identifier strings, to avoid reveal by
    # lexicographic identifier order even in the default view.
    keys = sorted(left.keys() | right.keys(),
                  key=lambda key: (left[key][0].position if key in left else MAX_COMPONENTS + 1,
                                   right[key][0].position if key in right else MAX_COMPONENTS + 1))
    for key in keys:
        olds, news = left.get(key, []), right.get(key, [])
        license_delta: dict[str, Any] = {"status": "not_matched_unique"}
        edge_delta: dict[str, Any] = {"status": "not_matched_unique"}
        scope_delta: dict[str, Any] = {"status": "not_matched_unique"}
        role_changed: Optional[bool] = None
        if len(olds) > 1 or len(news) > 1:
            status = "ambiguous_identity"
        elif not olds or not news:
            status = ("added_observation" if news else "removed_observation") if complete else "unmatched_incomplete_inventory"
        else:
            old, new = olds[0], news[0]
            assert old.purl is not None and new.purl is not None
            if old.purl.version is None or new.purl.version is None:
                status = "version_unknown"
            else:
                status = "same_version" if old.purl.version == new.purl.version else "updated_version"
            role_changed = old.role != new.role
            role_changes += int(role_changed)
            license_delta = _license_delta(old, new, same_format)
            for role, view in license_delta.get("roles", {}).items():
                if view["exact_id_changed"]:
                    exact_license_changes[role] += 1
                evidence_transitions[role][view["evidence_transition"]] += 1
            edge_delta = _edge_delta(base, candidate, old, new, left, right)
            graph[edge_delta["status"]] += 1
            if edge_delta["status"] == "recorded_outgoing_edges_compared":
                graph["edges_only_in_base"] += edge_delta["only_in_base"]
                graph["edges_only_in_candidate"] += edge_delta["only_in_candidate"]
                graph["edges_unchanged"] += edge_delta["unchanged"]
                if edge_delta["only_in_base"] or edge_delta["only_in_candidate"]:
                    graph["matched_sources_with_observed_edge_change"] += 1
            if base.format == candidate.format == "cyclonedx" and old.scope is not None and new.scope is not None:
                scope_status = "same_explicit_scope" if old.scope == new.scope else "changed_explicit_scope"
                scope_delta = {"status": scope_status, "base": old.scope, "candidate": new.scope}
            else:
                scope_delta = {"status": "explicit_scope_unavailable"}
            scopes[scope_delta["status"]] += 1
        counts[status] += 1
        retain({"status": status, "base": _row_view(olds, policy, show_identifiers),
                            "candidate": _row_view(news, policy, show_identifiers), "license_fields": license_delta,
                            "dependency_edges": edge_delta, "scope": scope_delta, "recorded_role_changed": role_changed})
    for doc, name in ((base, "base"), (candidate, "candidate")):
        for row in doc.components:
            if row.purl is None:
                counts["unidentified_record"] += 1
                retain({"status": "unidentified_record",
                                    "base": _row_view([row] if name == "base" else [], policy, show_identifiers),
                                    "candidate": _row_view([row] if name == "candidate" else [], policy, show_identifiers),
                                    "license_fields": {"status": "not_matched_unique"},
                                    "dependency_edges": {"status": "not_matched_unique"},
                                    "scope": {"status": "not_matched_unique"}, "recorded_role_changed": None})
    # Changed/ambiguous rows before unchanged rows, bounded during traversal.
    details = (changed_details + same_details)[:MAX_DETAILS]
    return {"schema_version": 1, "advisory_only": True, "scope_verified": False,
            "base": _summary(base, left, policy, show_identifiers), "candidate": _summary(candidate, right, policy, show_identifiers),
            "status_counts": dict(counts), "all_records_have_purl_and_inventory_array": complete,
            "same_format": same_format, "recorded_role_changes": role_changes,
            "matched_exact_license_id_changes": dict(sorted(exact_license_changes.items())),
            "matched_license_evidence_transitions": {role: dict(sorted(values.items()))
                                                     for role, values in sorted(evidence_transitions.items())},
            "ecosystem_observation_changes": _ecosystem_changes(base, candidate),
            "license_observation_changes": _global_license_delta(base, candidate, same_format, show_identifiers),
            "graph_changes": dict(sorted(graph.items())),
            "component_scope_changes": dict(sorted(scopes.items())),
            "size_evidence": "unavailable_no_compatible_standard_byte_size_field",
            "details": details, "omitted_details": max(0, total_details - len(details)),
            "local_identifier_display": show_identifiers, "license_policy_supplied": policy is not None,
            "interpretation": [_INVENTORY_NOTE, _LICENSE_NOTE, _GRAPH_NOTE, _PRIVACY_NOTE,
                               "No compatible standard package byte-size field is used. Arbitrary properties are ignored.",
                               "Opt-in component coordinate/version fields can contain private identity tokens; keep local."
                               if show_identifiers else "Component coordinate and version strings withheld."]}


def render_text(report: dict[str, Any]) -> str:
    b, c = report["base"], report["candidate"]
    lines = ["SBOM inventory comparison (advisory only).",
             f"Recorded components: {b['component_records']} -> {c['component_records']}.",
             f"Formats: {b['format']} {b['spec_version']} -> {c['format']} {c['spec_version']}.",
             "Observed statuses: " + ", ".join(f"{k}={v}" for k, v in report["status_counts"].items())]
    if not report["all_records_have_purl_and_inventory_array"]:
        lines.append("Inventory matching incomplete: some records or component arrays do not establish identity.")
    ecosystem = report["ecosystem_observation_changes"]
    if ecosystem["types_observed_only_in_base"] or ecosystem["types_observed_only_in_candidate"]:
        lines.append("Recorded PURL types only in base: " + (", ".join(ecosystem["types_observed_only_in_base"]) or "none"))
        lines.append("Recorded PURL types only in candidate: " + (", ".join(ecosystem["types_observed_only_in_candidate"]) or "none"))
        lines.append(_ECOSYSTEM_NOTE)
    lines.append("License evidence by role:")
    for side, summary in (("base", b), ("candidate", c)):
        for role, info in summary["license_inventory"].items():
            lines.append(f"  {side} {role}: " + ", ".join(f"{k}={v}" for k, v in info["states"].items()))
            if report["license_policy_supplied"]:
                lines.append("    Exact-ID policy advisory: " + ", ".join(f"{k}={v}" for k, v in info["policy_advisory"].items()))
        if summary["import_limitations"]:
            lines.append(f"  {side} limitations: " + ", ".join(f"{k}={v}" for k, v in summary["import_limitations"].items()))
    if report["license_observation_changes"]["status"] == "recorded_license_observations":
        for role, view in report["license_observation_changes"]["roles"].items():
            lines.append(f"  {role}: {view['ids_with_observation_count_change']} recognized IDs with count changes.")
    else:
        lines.append("Different format license roles not compared for equivalence.")
    if report["matched_exact_license_id_changes"]:
        lines.append("Matched exact-ID changes: " + ", ".join(f"{k}={v}" for k, v in report["matched_exact_license_id_changes"].items()))
    for role, transitions in report["matched_license_evidence_transitions"].items():
        if transitions.get("exact_to_unknown"):
            lines.append(f"{role}: {transitions['exact_to_unknown']} matched records lost exact-ID evidence "
                         "(not proof that the actual license changed).")
    lines.append("Recorded graph changes: " + (", ".join(f"{k}={v}" for k, v in report["graph_changes"].items())
                                               or "unavailable"))
    lines.append("Explicit component scope: " + (", ".join(f"{k}={v}" for k, v in report["component_scope_changes"].items())
                                                  or "unavailable"))
    lines.append("Size change: unavailable (no compatible standardized byte-size evidence).")
    lines.append("First 10 inventory observations (changed, uncertain, then unchanged):")
    for row in report["details"][:10]:
        a, b = row["base"], row["candidate"]
        lines.append(f"  {row['status']}: base positions {[v['position'] for v in a['records']]}; "
                     f"candidate positions {[v['position'] for v in b['records']]}")
        if row["scope"]["status"] == "changed_explicit_scope":
            lines.append(f"    Explicit scope: {row['scope']['base']} -> {row['scope']['candidate']}.")
        if any(v["recorded_metadata_changed"] for v in row["license_fields"].get("roles", {}).values()):
            lines.append("    Recorded license fields changed; review the separate license roles.")
            if any(v["evidence_transition"] == "exact_to_unknown" for v in row["license_fields"]["roles"].values()):
                lines.append("    Exact-ID evidence became unknown/inconclusive, not a confirmed license change.")
        edge = row["dependency_edges"]
        if edge.get("only_in_base") or edge.get("only_in_candidate"):
            lines.append(f"    Recorded outgoing edge observations: {edge['base_recorded']} -> {edge['candidate_recorded']} "
                         f"({edge['only_in_candidate']} candidate-only, {edge['only_in_base']} base-only).")
        if report["local_identifier_display"]:
            tokens = [{k: item.get(k) for k in ("coordinate", "package_type", "version")}
                      for item in b["records"] or a["records"]]
            lines.append("    " + json.dumps(tokens, ensure_ascii=True, sort_keys=True))
    lines.extend(report["interpretation"])
    return "\n".join(lines)


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise SBOMError("Duplicate JSON object key.")
        result[key] = value
    return result


def _number(value: str) -> int:
    if len(value.lstrip("-")) > 32:
        raise SBOMError("Unsupported JSON integer length.")
    return int(value)


def _no_constant(value: str) -> Any:
    raise SBOMError("Nonfinite JSON number.")


def _preflight(raw: bytes) -> None:
    quoted = escaped = False
    count = depth = 0
    for ch in raw:
        if quoted:
            if escaped:
                escaped = False
            elif ch == 92:
                escaped = True
            elif ch == 34:
                quoted = False
        elif ch == 34:
            quoted = True
        elif ch in (91, 123):
            depth += 1
            count += 1
            if depth > MAX_DEPTH:
                raise SBOMError("JSON nesting exceeds the supported limit.")
        elif ch in (93, 125):
            depth -= 1
            if depth < 0:
                raise SBOMError("Invalid JSON structure.")
        elif ch in (44, 58):
            count += 1
        if count > MAX_STRUCTURE:
            raise SBOMError("JSON structure exceeds the supported limit.")


def _read(path: str, cap: int) -> Any:
    try:
        if path == "-":
            if sys.stdin.isatty():
                raise SBOMError("Pipe a local JSON document into standard input or specify a file.")
            raw = sys.stdin.buffer.read(cap + 1)
        else:
            if (not path or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", path)
                    or path.replace("\\", "/").startswith(("//", "/??/"))):
                raise SBOMError("Select a local regular JSON file.")
            before = os.lstat(path)
            reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & reparse:
                raise SBOMError("Select a regular file, not a link, directory or device.")
            if before.st_size > cap:
                raise SBOMError("JSON file exceeds the supported byte limit.")
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb") as stream:
                actual = os.fstat(stream.fileno())
                if not stat.S_ISREG(actual.st_mode) or not os.path.samestat(before, actual):
                    raise SBOMError("JSON file changed while opening.")
                raw = stream.read(cap + 1)
        if len(raw) > cap:
            raise SBOMError("JSON input exceeds the supported byte limit.")
        _preflight(raw)
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_int=_number,
                          parse_constant=_no_constant)
    except SBOMError:
        raise
    except (OSError, ValueError, RecursionError, ArithmeticError):
        raise SBOMError("Cannot read a valid local UTF-8 JSON file.") from None


def read_sbom(path: str, format: str = "auto") -> SBOM:
    return parse_sbom(_read(path, MAX_BYTES), format)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-sbom: invalid arguments; see --help.\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-sbom", description=__doc__)
    parser.add_argument("base", help="saved baseline SBOM JSON or '-' for stdin")
    parser.add_argument("candidate", help="saved candidate SBOM JSON or '-' for stdin")
    parser.add_argument("--json", action="store_true", help="emit bounded schema-v1 JSON")
    parser.add_argument("--show-identifiers", action="store_true", help="private coordinate/version/known license ID details")
    parser.add_argument("--license-policy", help="local exact-ID allow/deny JSON; advisory only")
    args = parser.parse_args(argv)
    try:
        if [args.base, args.candidate, args.license_policy].count("-") > 1:
            raise SBOMError("At most one input can use stdin.")
        base = read_sbom(args.base)
        candidate = read_sbom(args.candidate)
        policy = parse_policy(_read(args.license_policy, 256 * 1024)) if args.license_policy is not None else None
        report = compare_sboms(base, candidate, policy, args.show_identifiers)
        print(json.dumps(report, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False)
              if args.json else render_text(report))
        sys.stdout.flush()
    except SBOMError as exc:
        print(f"coverwhy-sbom: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
