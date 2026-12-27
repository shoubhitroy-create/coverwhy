"""Offline release lifecycle metadata, not publishing or release authorization."""
from ._core import boolean, choice, digest, distinct, index, integer, nullable, pair_map, require, rows, shape, token


def support(d,r):
    shape(d,"as_of","support_calendar","active_deployments")
    now=integer(d["as_of"]);dates=index(rows(d["support_calendar"],"id","support_until"))
    for _,row in dates.values():integer(row["support_until"])
    for pos,row in enumerate(rows(d["active_deployments"],"version"),1):
        key=token(row["version"])
        if key not in dates:r.unknown("active-version-support-window-unrecorded",pos)
        elif now>=dates[key][1]["support_until"]:r.review("active-version-outside-declared-support-window",pos)


def immutable_labels(d,r):
    shape(d,"same_catalog_scope","before","after")
    before=index(rows(d["before"],"id","digest","immutable"))
    after=index(rows(d["after"],"id","digest","immutable"))
    for group in (before,after):
        for _,row in group.values():digest(row["digest"]);boolean(row["immutable"])
    if not boolean(d["same_catalog_scope"]):r.unknown("release-catalog-scope-unconfirmed");return
    for key,(pos,row) in before.items():
        if not row["immutable"]:continue
        if key not in after:r.unknown("previously-immutable-label-not-observed",pos)
        elif row["digest"]!=after[key][1]["digest"]:r.review("immutable-label-content-identity-changed",pos)
        elif not after[key][1]["immutable"]:r.review("immutable-label-policy-no-longer-recorded",pos)


def expiry(d,r):
    shape(d,"live_references","rollback_references","planned_evictions")
    live=distinct(d["live_references"],digest);rollback=distinct(d["rollback_references"],digest)
    planned=d["planned_evictions"];distinct(planned,digest)
    for pos,key in enumerate(planned,1):
        if key in live:r.review("eviction-proposed-for-live-deployment-artifact",pos)
        if key in rollback:r.review("eviction-proposed-for-declared-rollback-target",pos)


def channel(d,r):
    shape(d,"channels","proposed_publications")
    contracts=index(rows(d["channels"],"id","allowed_classes"))
    for _,row in contracts.values():distinct(row["allowed_classes"],lambda v:choice(v,"stable","candidate","nightly","development"))
    for pos,row in enumerate(rows(d["proposed_publications"],"channel","release_class"),1):
        key=token(row["channel"]);kind=choice(row["release_class"],"stable","candidate","nightly","development","unknown")
        if key not in contracts or kind=="unknown":r.unknown("channel-class-contract-or-class-unverified",pos)
        elif kind not in contracts[key][1]["allowed_classes"]:r.review("release-class-not-allowed-for-channel",pos)


def component_skew(d,r):
    shape(d,"version_inventory","pairs","attestations")
    versions=index(rows(d["version_inventory"],"id","version"))
    for _,row in versions.values():nullable(row["version"],token)
    allowed={}
    for row in rows(d["attestations"],"source","target","source_version","target_version","status"):
        key=tuple(token(row[k]) for k in ("source","target","source_version","target_version"))
        require(key not in allowed,"Duplicate component compatibility attestation.")
        allowed[key]=choice(row["status"],"compatible","incompatible","unknown")
    for pos,row in enumerate(rows(d["pairs"],"source","target"),1):
        first,second=token(row["source"]),token(row["target"])
        a=versions.get(first);b=versions.get(second)
        if a is None or b is None or a[1]["version"] is None or b[1]["version"] is None:
            r.unknown("one-component-version-unverified",pos);continue
        state=allowed.get((first,second,a[1]["version"],b[1]["version"]))
        if state=="incompatible":r.review("exact-component-version-pair-reported-incompatible",pos)
        elif state!="compatible":r.unknown("exact-component-version-pair-unattested",pos)


def dwell(d,r):
    shape(d,"stages")
    seen=set()
    for pos,row in enumerate(rows(d["stages"],"id","traffic_effective_at","advanced_at","minimum_dwell_seconds"),1):
        key=token(row["id"]);require(key not in seen,"Duplicate rollout stage.")
        seen.add(key)
        start=nullable(row["traffic_effective_at"],integer);advanced=nullable(row["advanced_at"],integer)
        min_dwell=integer(row["minimum_dwell_seconds"])
        if start is None or advanced is None:r.unknown("stage-dwell-timing-unverified",pos)
        elif advanced<start:r.unknown("stage-advancement-precedes-traffic-effective-time",pos)
        elif advanced-start<min_dwell:r.review("stage-advanced-before-minimum-dwell",pos,elapsed=advanced-start,minimum=min_dwell)


def canary(d,r):
    shape(d,"same_scope","minimum_events_per_arm","allowed_increase_bp","baseline","candidate")
    same=boolean(d["same_scope"]);minimum=integer(d["minimum_events_per_arm"],1)
    allowed=integer(d["allowed_increase_bp"],high=10000)
    a=shape(d["baseline"],"events","failures");b=shape(d["candidate"],"events","failures")
    n1=integer(a["events"]);f1=integer(a["failures"],high=n1);n2=integer(b["events"]);f2=integer(b["failures"],high=n2)
    if not same or n1<minimum or n2<minimum:r.unknown("canary-policy-comparison-not-comparable-or-under-minimum");return
    if (f2*n1-f1*n2)*10000>allowed*n1*n2:
        r.review("observed-canary-failure-fraction-increase-over-budget")
    r.metrics.update({"baseline_events":n1,"baseline_failures":f1,"candidate_events":n2,"candidate_failures":f2})


def flag_rules(d,r):
    shape(d,"default","ordered_rules","expected_assignments")
    default=boolean(d["default"]);rules=[]
    for row in rows(d["ordered_rules"],"environment","cohort","enabled"):
        rules.append((token(row["environment"]),token(row["cohort"]),boolean(row["enabled"])))
    for pos,row in enumerate(rows(d["expected_assignments"],"environment","cohort","enabled"),1):
        env=token(row["environment"]);cohort=token(row["cohort"]);want=boolean(row["enabled"])
        actual=next((state for ee,cc,state in rules if ee==env and cc==cohort),default)
        if actual!=want:r.review("first-exact-cohort-rule-result-differs-from-expected",pos)


def flag_expiry(d,r):
    shape(d,"as_of","flags","active_references","planned_removals")
    now=integer(d["as_of"]);flags=index(rows(d["flags"],"id","review_due"))
    active=distinct(d["active_references"]);removals=distinct(d["planned_removals"])
    for key,(pos,row) in flags.items():
        due=integer(row["review_due"])
        if now>due and key in active:r.review("active-flag-past-declared-review-date",pos)
        if key in removals and key in active:r.review("flag-removal-conflicts-with-active-reference",pos)
    if active-flags.keys():r.unknown("active-flag-reference-not-in-inventory",count=len(active-flags.keys()))
    if removals-flags.keys():r.unknown("planned-flag-removal-identity-not-in-inventory",count=len(removals-flags.keys()))


def signoffs(d,r):
    shape(d,"change_digest","as_of","minimum_distinct_reviewers","role_requirements","receipts")
    desired=digest(d["change_digest"]);now=integer(d["as_of"]);quorum=integer(d["minimum_distinct_reviewers"],1,256)
    req=index(rows(d["role_requirements"],"id","minimum_reviewers"))
    for _,row in req.values():integer(row["minimum_reviewers"],1,256)
    receipts=pair_map(rows(d["receipts"],"role","reviewer","change_digest","recorded_at","expires_at","decision"),"role","reviewer")
    counts={key:set() for key in req};all_people=set()
    for (role,person),(pos,row) in receipts.items():
        revision=digest(row["change_digest"]);recorded=integer(row["recorded_at"])
        expiry_time=integer(row["expires_at"],low=recorded)
        decision=choice(row["decision"],"approved","rejected","unknown")
        if revision!=desired or not recorded<=now<expiry_time:r.unknown("signoff-not-current-for-exact-change",pos);continue
        if decision=="rejected":r.review("recorded-current-signoff-rejected",pos)
        elif decision=="unknown":r.unknown("signoff-outcome-unverified",pos)
        elif role in counts:counts[role].add(person);all_people.add(person)
    for key,(pos,row) in req.items():
        if len(counts[key])<row["minimum_reviewers"]:r.unknown("role-signoff-receipts-below-required-count",pos)
    if len(all_people)<quorum:r.unknown("distinct-reviewer-receipts-below-declared-quorum",observed=len(all_people),required=quorum)


WORKFLOWS={
 "active-version-support-window":("Are active deployed versions inside their explicitly declared support calendar?",support),
 "immutable-release-label-drift":("Did a previously recorded immutable release label change content identity in the same catalog?",immutable_labels),
 "release-artifact-eviction-review":("Would a supplied artifact eviction plan conflict with live or rollback references?",expiry),
 "release-channel-class-policy":("Does the declared release class fit the explicit target channel policy?",channel),
 "deployed-component-version-pairs":("Are exact cross-component deployed version pairs attested as compatible?",component_skew),
 "rollout-stage-dwell":("Did an observed rollout advance before the declared dwell after traffic became effective?",dwell),
 "canary-failure-fraction-policy":("Does exact observed comparable canary failure fraction exceed the explicit allowed increase?",canary),
 "cohort-flag-first-rule":("Under declared exact first-match flag rules, do cohort/environment outcomes match expectations?",flag_rules),
 "flag-lifecycle-reference-review":("Are active flags overdue for review or planned removal while referenced?",flag_expiry),
 "change-signoff-receipt-quorum":("Do current exact-change signoff receipts meet explicit role and distinct-reviewer counts?",signoffs),
}
