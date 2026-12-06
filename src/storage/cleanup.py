"""Snapshot cleanup: plan first, apply second, always reversible.

The site's gates are enforced at extraction and render time, which keeps new
junk out but does nothing about rows that already reached the database. This
module reconciles old rows with today's rules without deleting real news:

  * entities that fail the publishability gate lose their dossier row (their
    events stay untouched — only the mention link disappears);
  * entities that name a place or a person get the correct `kind` so they are
    filed under /topics/ or /people/ instead of /companies/;
  * a singular/plural pair of the same concept is merged into one dossier,
    de-duplicating the event links and re-keying the brief;
  * the same story fetched twice (once from the publisher, once through an
    unresolved Google News redirect) is collapsed into the direct-URL row,
    carrying every entity link over.

`build_plan()` is pure read-only. `apply_plan()` needs a backup path and
refuses to commit unless the post-state passes foreign-key and integrity
checks and matches the plan's expected counts.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..pipeline.entities import (
    EntityVocab,
    classify_kind,
    entity_vocab,
    is_generic_word,
    is_publishable_entity,
)
from ..pipeline.filter import clean_title
from ..sources.base import decode_entities

# Hand-vetted exceptions where the shape of the name says nothing useful.
# `Musk` is a bare single token, so `classify_kind` calls it a company.
KIND_OVERRIDES: dict[str, str] = {
    "musk": "person",
    # "Yale's Jeffrey Sonnenfeld warns…" — a professor, not a company.
    "sonnenfeld": "person",
    # Office-holders arrive as bare surnames ("Lutnick reportedly backs out of
    # Senate testimony"), and a single token with no suffix reads as a company.
    # Both are people, and filing them under /companies/ publishes a nonsense
    # dossier ("Lutnick — companies").
    "lutnick": "person",
    "trump": "person",
    # Senator Warren on the Nvidia hearings — a single token again, and "warren"
    # is also a rabbit colony, so the shape says nothing either way.
    "warren": "person",
}

# Rows created by extraction bugs that the *fixed* extractor can no longer
# produce, but which the publish gate cannot reject on shape alone. Each entry
# is tied to one recorded mention, so this is a repair list, not a blocklist:
#   doesn        "Business Model Doesn't" — the contraction stem of "Doesn't"
#   barron       "… - Barron's" — publisher tail, truncated at the apostrophe
#   denny        "Denny's welcomes…" — brand possessive, truncated the same way
#   flipitmoney  the outlet's own name, extracted as the subject of its story
# The extractor rules (contraction stems, possessive handling, publisher-name
# check) stop these from being created again; this map only removes the rows
# that already exist.
FRAGMENT_ARTIFACTS: dict[str, str] = {
    "doesn": "缩写 Doesn't 的词干片段",
    "barron": "发布商尾缀 Barron's 被撇号截断",
    "denny": "品牌所有格 Denny's 被撇号截断",
    "flipitmoney": "发布商自身名称被当作报道主体",
}

# Why a row's kind changed, in the plan output. Kept next to the overrides so
# "product", "topic" and "person" corrections are never reported as one number.
RECLASSIFY_REASONS: dict[str, str] = {
    "person": "明确为个人",
    "topic": "地理/类别名词归入 topic",
    "product": "产品/平台名归入 product",
}

# A stored field is repaired only when it still contains an entity reference.
# Without this guard the repair would also reshuffle ordinary double spaces and
# touch rows that have nothing to do with HTML decoding.
_ENTITY_REF = re.compile(
    r"&(?:[a-zA-Z][a-zA-Z0-9]{1,31}|#\d{1,6}|#x[0-9a-fA-F]{1,6});"
)


def _repair_text(value: str | None) -> str:
    """Decode HTML entities in a stored field, once.

    Idempotent by construction rather than by promise: after the first pass the
    text holds no `&…;` reference, so the guard above makes the second pass a
    no-op. That is what lets stage 5 assert "running the plan twice changes
    zero rows" without special-casing.
    """
    if not value or not _ENTITY_REF.search(value):
        return value or ""
    return re.sub(r"\s+", " ", decode_entities(value)).strip()

# Same concept, two spellings. The curated plural topic wins: it is the row
# already listed on /topics/ and it holds more events.
ENTITY_MERGES: dict[str, str] = {
    "chip": "chips",
    # Starlink is a SpaceX division, and two dispatches under its own name do
    # not make a dossier worth indexing. The stories read correctly on SpaceX's
    # page, which already carries fifteen.
    "starlink": "spacex",
    # "Jensen Huang's brutal congressional hearing" — extraction sees the
    # possessive as a name of its own ("Huang's", and again with a curly
    # apostrophe from the publisher). Two rows, same slug `huangs`, a company
    # dossier about a person, published. Both belong to Jensen Huang.
    "huang's": "jensen huang",
    "huang\u2019s": "jensen huang",
}

# Merges that are hand-vetted may join two different kinds: the possessive row
# is a misread of the person, not a separate concept. Without this the kind
# guard below refuses the correction and the bad page survives.
KIND_AGNOSTIC_MERGES = {"huang's", "huang\u2019s"}

# Historical rows created by a known extraction bug. These names are NOT put
# on the entity blocklist: "York" is a real place name. A row is dropped only
# when *every* linked mention is explained by a longer name that the old
# regex truncated. One independent mention ("York-based startup ...") keeps
# the row, so a genuine York company discovered later is never deleted.
TRUNCATION_ARTIFACTS: dict[str, tuple[str, ...]] = {
    # "The New York" -> "York" (STOPWORDS stripped "The"/"New"); the stored
    # bad row then matched "New-York" in another headline and reinforced itself.
    "york": (r"new[\s-]+york",),
}


@dataclass
class EntityRef:
    key: str
    name: str
    kind: str
    derived: int
    links: int


@dataclass
class MergeEntity:
    source: str
    target: str
    moved: int            # links that will be created on the target
    already_linked: int   # links dropped because the target already had them
    brief: str | None


@dataclass
class Reclassify:
    key: str
    name: str
    old_kind: str
    new_kind: str
    reason: str


@dataclass
class DropEntity:
    key: str
    name: str
    kind: str
    derived: int
    links: int
    reason: str


@dataclass
class MergeEvent:
    drop_id: str
    keep_id: str
    title: str
    source_name: str
    duplicate_of: str
    links: int


@dataclass
class HeldEntity:
    """Row kept as-is but withheld from publication by editorial review."""

    key: str
    name: str
    kind: str
    links: int
    reason: str


@dataclass
class TextRepair:
    """One field whose stored text still contains a raw HTML entity."""

    event_id: str
    field: str
    old: str
    new: str


@dataclass
class NewEntity:
    """A missing real subject that the plan adds and links to its events.

    Stage 5 needs this in the same transaction as the deletions: creating
    "Rival" in a second write would leave a window where the archive has the
    deleted junk and not the replacement. `event_ids` are the events the
    entity is the subject of; the link insert is `insert or ignore`, so an
    already-correct link is not duplicated.
    """

    key: str
    slug: str
    name: str
    kind: str
    derived: int
    event_ids: list[str]
    reason: str
    description: str = ""


@dataclass
class Plan:
    additions: list[NewEntity] = field(default_factory=list)
    merges: list[MergeEntity] = field(default_factory=list)
    reclassify: list[Reclassify] = field(default_factory=list)
    held: list[HeldEntity] = field(default_factory=list)
    drops: list[DropEntity] = field(default_factory=list)
    event_merges: list[MergeEvent] = field(default_factory=list)
    repairs: list[TextRepair] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (
            self.additions or self.merges or self.reclassify or self.drops
            or self.event_merges or self.repairs
        )

    def as_dict(self) -> dict:
        return {
            "additions": [a.__dict__ for a in self.additions],
            "merges": [m.__dict__ for m in self.merges],
            "reclassify": [r.__dict__ for r in self.reclassify],
            "held": [h.__dict__ for h in self.held],
            "drops": [d.__dict__ for d in self.drops],
            "event_merges": [m.__dict__ for m in self.event_merges],
            "repairs": [r.__dict__ for r in self.repairs],
            "notes": self.notes,
        }


# --------------------------------------------------------------------------
# planning
# --------------------------------------------------------------------------

def _normalized_title(title: str, source_name: str) -> str:
    cleaned = clean_title(title or "", source_name or "")
    cleaned = re.sub(r"[^a-z0-9 ]", "", cleaned.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _entities(conn: sqlite3.Connection) -> dict[str, EntityRef]:
    rows = conn.execute(
        """
        select e.key, e.name, e.kind, coalesce(e.derived, 0), count(ee.id)
        from entities e left join event_entities ee on ee.entity_id = e.id
        group by e.id
        """
    ).fetchall()
    return {
        key: EntityRef(key=key, name=name, kind=kind, derived=int(derived), links=int(links))
        for key, name, kind, derived, links in rows
    }


def _event_rows(conn: sqlite3.Connection) -> list[tuple]:
    return conn.execute(
        "select id, title, url, source_name, published, created_at from events"
    ).fetchall()


def _link_count(conn: sqlite3.Connection, event_id: str) -> int:
    return conn.execute(
        "select count(*) from event_entities where event_id = ?", (event_id,)
    ).fetchone()[0]


def _is_truncation_artifact(conn: sqlite3.Connection, ref: EntityRef) -> bool:
    """True only if every linked mention is part of a longer, truncated name."""
    patterns = TRUNCATION_ARTIFACTS.get(ref.key)
    if not patterns or ref.links == 0:
        return False
    rows = conn.execute(
        """
        select e.title, e.summary from events e
        join event_entities ee on ee.event_id = e.id
        join entities en on en.id = ee.entity_id
        where en.key = ?
        """,
        (ref.key,),
    ).fetchall()
    if not rows:
        return False
    token = re.escape(ref.key)
    for title, summary in rows:
        residual = f"{title or ''} {summary or ''}"
        for pattern in patterns:
            residual = re.sub(pattern, " ", residual, flags=re.IGNORECASE)
        if re.search(r"(?<![A-Za-z])" + token + r"(?![A-Za-z])", residual, re.IGNORECASE):
            return False  # an independent mention means this is a real name
    return True


def _briefs(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("select entity_key from briefs")}


def build_plan(
    conn: sqlite3.Connection,
    *,
    merges: dict[str, str] | None = None,
    overrides: dict[str, str] | None = None,
    curated_keys: set[str] | None = None,
    vocab: EntityVocab | None = None,
) -> Plan:
    """Work out what a cleanup would do. Never writes.

    `curated_keys` is the set of gazetteer names still present in the config.
    When supplied, derived=0 rows whose entry has been removed are treated as
    orphans and dropped. None (the default) keeps the old behaviour, so this
    module stays usable without loading site.yaml.

    `vocab` is the same product / category / hold vocabulary the extractor and
    the renderer use. Passing it explicitly keeps a cleanup run from "fixing"
    a product back into a company because it read a different list.
    """
    merges = dict(ENTITY_MERGES if merges is None else merges)
    overrides = dict(KIND_OVERRIDES if overrides is None else overrides)
    vocab = vocab or entity_vocab()
    plan = Plan()
    entities = _entities(conn)
    briefs = _briefs(conn)
    merge_sources: set[str] = set()

    # 1) concept pairs -> one dossier
    for source, target in merges.items():
        src, dst = entities.get(source), entities.get(target)
        if not src or not dst:
            plan.notes.append(f"跳过合并 {source} -> {target}: 实体不存在")
            continue
        # A singular filler row ("Chip") is often mislabelled as a company while
        # the curated topic it duplicates is a topic. The source row's kind is
        # discarded either way, so only a mismatch between two rows that would
        # both survive is grounds to stop.
        if (
            src.kind != dst.kind
            and source not in KIND_AGNOSTIC_MERGES
            and is_publishable_entity(src.name, src.derived, src.links)
        ):
            plan.notes.append(
                f"跳过合并 {source} -> {target}: kind 不一致 ({src.kind} vs {dst.kind})"
            )
            continue
        already = conn.execute(
            """
            select count(*) from event_entities a
            join event_entities b on a.event_id = b.event_id
            where a.entity_id = (select id from entities where key = ?)
              and b.entity_id = (select id from entities where key = ?)
            """,
            (source, target),
        ).fetchone()[0]
        plan.merges.append(
            MergeEntity(
                source=source, target=target,
                moved=src.links - already, already_linked=already,
                brief=source if source in briefs else None,
            )
        )
        merge_sources.add(source)

    # 1b) possessives of a subject that is already stored -> that subject
    # "aws's" is grammar, not a second company. The extractor no longer creates
    # these, but rows written before that fix still hold links; moving them
    # back is better than deleting the reports they point at.
    for key in sorted(entities):
        if key in merge_sources:
            continue
        match = re.match(r"^(.+)['\u2019]s$", key)
        if not match:
            continue
        target = match.group(1)
        src, dst = entities.get(key), entities.get(target)
        if not dst:
            # No subject to attach the links to: the possessive was the only
            # spelling this archive ever saw, which is what a sentence like
            # "AWS's share of the market" leaves behind.
            plan.drops.append(
                DropEntity(
                    key=key, name=src.name, kind=src.kind, derived=src.derived,
                    links=src.links, reason="所有格形式，不是独立实体",
                )
            )
            continue
        already = conn.execute(
            """
            select count(*) from event_entities a
            join event_entities b on a.event_id = b.event_id
            where a.entity_id = (select id from entities where key = ?)
              and b.entity_id = (select id from entities where key = ?)
            """,
            (key, target),
        ).fetchone()[0]
        plan.merges.append(
            MergeEntity(
                source=key, target=target,
                moved=src.links - already, already_linked=already,
                brief=key if key in briefs else None,
            )
        )
        merge_sources.add(key)

    # 2) kind corrections on rows that survive
    for ref in sorted(entities.values(), key=lambda r: r.key):
        if ref.key in merge_sources:
            continue
        wanted = overrides.get(ref.key)
        if wanted is None:
            # Curated gazetteer rows (derived=0) carry hand-set kinds.
            if ref.derived == 0:
                continue
            wanted = classify_kind(ref.name, vocab)
        if wanted == ref.kind:
            continue
        plan.reclassify.append(
            Reclassify(
                key=ref.key, name=ref.name, old_kind=ref.kind,
                new_kind=wanted, reason=RECLASSIFY_REASONS.get(wanted, "类型修正"),
            )
        )

    # 3) entities that should never have had a page
    for ref in sorted(entities.values(), key=lambda r: r.key):
        if ref.key in merge_sources:
            continue
        # Editorial hold comes before any gate: the row is neither deleted nor
        # re-typeset, it simply does not publish until a human lifts the entry.
        if ref.key in vocab.hold:
            plan.held.append(
                HeldEntity(
                    key=ref.key, name=ref.name, kind=ref.kind, links=ref.links,
                    reason=vocab.hold[ref.key] or "人工暂缓",
                )
            )
            continue
        # A recorded single-mention artifact. If the name ever accumulates real
        # coverage it is no longer an artifact, so the rule stops applying.
        if ref.key in FRAGMENT_ARTIFACTS and ref.links <= 1:
            plan.drops.append(
                DropEntity(
                    key=ref.key, name=ref.name, kind=ref.kind, derived=ref.derived,
                    links=ref.links, reason=FRAGMENT_ARTIFACTS[ref.key],
                )
            )
            continue
        in_gazetteer = (
            curated_keys is None or not curated_keys or ref.key in curated_keys
        )
        if _is_truncation_artifact(conn, ref):
            plan.drops.append(
                DropEntity(
                    key=ref.key, name=ref.name, kind=ref.kind, derived=ref.derived,
                    links=ref.links,
                    reason="提取规则截断产生的历史片段（New York → York）",
                )
            )
            continue
        if is_publishable_entity(
            ref.name, ref.derived, ref.links, curated=in_gazetteer
        ):
            continue
        # A pending sighting (derived=2, one mention) is stored on purpose: it
        # is waiting for a second outlet, not waiting to be deleted. Dropping it
        # here would make "held back until two events" impossible, because this
        # reconcile runs on every build.
        if ref.derived >= 2 and ref.links < 2 and not is_generic_word(ref.name):
            continue
        reason = (
            "人工词表已移除的孤儿实体"
            if ref.derived == 0 and not in_gazetteer
            else "未通过发布门禁（泛词/媒体名/单次出现）"
        )
        plan.drops.append(
            DropEntity(
                key=ref.key, name=ref.name, kind=ref.kind, derived=ref.derived,
                links=ref.links, reason=reason,
            )
        )

    # 4) the same story stored twice
    groups: dict[tuple[str, str], list[tuple]] = {}
    for row in _event_rows(conn):
        groups.setdefault((_normalized_title(row[1], row[3]), (row[3] or "").lower()), []).append(row)
    for (title_key, _source), rows in groups.items():
        if len(rows) < 2:
            continue
        rows.sort(key=lambda r: (
            1 if "news.google.com" in (r[2] or "") else 0,
            r[4] or "",
            r[0],
        ))
        keep = rows[0]
        for dup in rows[1:]:
            plan.event_merges.append(
                MergeEvent(
                    drop_id=dup[0], keep_id=keep[0], title=dup[1],
                    source_name=dup[3] or "", duplicate_of=keep[2],
                    links=_link_count(conn, dup[0]),
                )
            )

    # 5) stored text that still carries raw HTML entities
    for event_id, title, summary in conn.execute(
        "select id, title, summary from events"
    ).fetchall():
        for column, value in (("title", title), ("summary", summary)):
            fixed = _repair_text(value)
            if fixed != (value or ""):
                plan.repairs.append(
                    TextRepair(event_id, column, value or "", fixed)
                )

    if plan.merges or plan.drops or plan.event_merges:
        plan.notes.append("事件本身不会被删除；只有重复报道才会合并并删除重复的那一条")
    if plan.held:
        plan.notes.append("人工暂缓的实体不改 kind、不删关联，仅不发布；解除只需删掉配置项")
    if plan.repairs:
        plan.notes.append("文本修复只解码 HTML 实体，不改标题措辞；重复执行第二次为 0 条")
    return plan


def render_plan(plan: Plan) -> str:
    lines: list[str] = []
    lines.append("=" * 70)
    lines.append("清理计划（dry-run，尚未写入）")
    lines.append("=" * 70)

    lines.append(f"\nA0. 新增缺失主体：{len(plan.additions)} 个（不发布，仅建立关联）")
    for a in plan.additions:
        lines.append(
            f"  {a.name:12s} key={a.key} slug={a.slug} kind={a.kind} "
            f"derived={a.derived} 关联事件={','.join(a.event_ids)}  {a.reason}"
        )

    lines.append(f"\nA. 概念合并：{len(plan.merges)} 项")
    for m in plan.merges:
        lines.append(
            f"  {m.source} -> {m.target}：转移 {m.moved} 条关联"
            f"（{m.already_linked} 条已指向目标）"
            + (f"，综述 {m.brief} 迁移到 {m.target}" if m.brief else "")
        )

    lines.append(f"\nB. kind 修正：{len(plan.reclassify)} 项（实体保留，只改类型）")
    for r in plan.reclassify:
        lines.append(f"  {r.name:24s} {r.old_kind:8s} -> {r.new_kind:8s} ({r.reason})")

    lines.append(f"\nC. 人工暂缓：{len(plan.held)} 项（数据不动，仅不发布）")
    for h in plan.held:
        lines.append(
            f"  {h.name:24s} kind={h.kind:8s} 关联={h.links}  {h.reason}"
        )

    lines.append(f"\nD. 删除无意义实体页：{len(plan.drops)} 项（事件保留）")
    for d in plan.drops:
        lines.append(
            f"  {d.name:26s} kind={d.kind:8s} derived={d.derived} 关联={d.links}  {d.reason}"
        )

    lines.append(f"\nE. 重复报道合并：{len(plan.event_merges)} 组")
    for m in plan.event_merges:
        lines.append(f"  删除 {m.drop_id[:12]} ← 保留 {m.keep_id[:12]}")
        lines.append(f"      {m.title[:70]}")
        lines.append(f"      [{m.source_name}] 关联 {m.links} 条")

    lines.append(f"\nF. HTML 实体修复：{len(plan.repairs)} 个字段")
    by_event: dict[str, int] = {}
    for r in plan.repairs:
        by_event[r.event_id] = by_event.get(r.event_id, 0) + 1
    lines.append(f"  涉及 {len(by_event)} 条事件（每条最多 2 个字段）")
    for r in plan.repairs[:8]:
        before = r.old[:58].replace("\xa0", " ")
        after = r.new[:58]
        lines.append(f"  {r.event_id[:12]}.{r.field}: {before!r}")
        lines.append(f"      -> {after!r}")
    if len(plan.repairs) > 8:
        lines.append(f"  … 其余 {len(plan.repairs) - 8} 个字段见 JSON 计划")

    if plan.notes:
        lines.append("\n说明")
        for n in plan.notes:
            lines.append(f"  - {n}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# applying
# --------------------------------------------------------------------------

def _select_dicts(conn: sqlite3.Connection, sql: str, params: list) -> list[dict]:
    """Rows as plain dicts so the undo file does not need a row_factory."""
    if not params:
        return []
    cur = conn.execute(sql, params)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _undo_snapshot(conn: sqlite3.Connection, plan: Plan) -> dict:
    """Rows the plan will delete, in a form that can be inserted back."""
    keys = [d.key for d in plan.drops] + [m.source for m in plan.merges]
    ids = [row[0] for row in conn.execute(
        "select id from entities where key in (%s)" % ",".join("?" * len(keys)), keys
    ).fetchall()] if keys else []
    event_ids = [m.drop_id for m in plan.event_merges]
    marks = ",".join("?" * len(ids))
    event_marks = ",".join("?" * len(event_ids))
    return {
        "entities": _select_dicts(conn, f"select * from entities where id in ({marks})", ids),
        "event_entities": _select_dicts(
            conn, f"select * from event_entities where entity_id in ({marks})", ids
        ),
        # links are also cascaded away with the duplicate event, so capture
        # them by event id as well: the two queries overlap on purpose
        "event_entities_of_events": _select_dicts(
            conn, f"select * from event_entities where event_id in ({event_marks})", event_ids
        ),
        "events": _select_dicts(
            conn, f"select * from events where id in ({event_marks})", event_ids
        ),
        "briefs": _select_dicts(
            conn,
            "select * from briefs where entity_key in (%s)" % ",".join("?" * len(plan.merges)),
            [m.source for m in plan.merges],
        ),
        # text repairs store only the exact previous value, so an undo restores
        # the field byte for byte instead of re-deriving it
        "repairs": [
            {"event_id": r.event_id, "field": r.field, "old": r.old}
            for r in plan.repairs
        ],
    }


def _execute_plan(conn: sqlite3.Connection, plan: Plan) -> None:
    """Run every statement of the plan. Caller owns the transaction.

    Statement order is the execution order agreed for stage 5: additions
    first (the replacement subject must exist before anything is deleted),
    then B kind corrections, then D deletions, then F text repairs. A/C/E have
    no statements by construction — C is a report, not a write.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
    for a in plan.additions:
        # Uniqueness is re-checked here, not only when the plan was built: the
        # plan may be an hour old and another run may have created the row.
        clash = conn.execute(
            "select key, slug from entities where key = ? or slug = ?", (a.key, a.slug)
        ).fetchall()
        if clash:
            raise RuntimeError(f"新增实体与现有行冲突：{a.key}/{a.slug} -> {clash[:3]}")
        cur = conn.execute(
            """insert into entities
               (key, slug, name, kind, description, derived, created_at)
               values (?, ?, ?, ?, ?, ?, ?)""",
            (a.key, a.slug, a.name, a.kind, a.description, a.derived, now),
        )
        for event_id in a.event_ids:
            conn.execute(
                "insert or ignore into event_entities (event_id, entity_id) values (?, ?)",
                (event_id, cur.lastrowid),
            )

    for m in plan.merges:
        conn.execute(
            """insert or ignore into event_entities (event_id, entity_id)
               select event_id, (select id from entities where key = ?)
               from event_entities
               where entity_id = (select id from entities where key = ?)""",
            (m.target, m.source),
        )
        if m.brief:
            conn.execute(
                """insert or ignore into briefs
                   (entity_key, title, body, event_count, generated_at, model)
                   select ?, title, body, event_count, generated_at, model
                   from briefs where entity_key = ?""",
                (m.target, m.source),
            )
            conn.execute("delete from briefs where entity_key = ?", (m.source,))
        conn.execute(
            "delete from event_entities where entity_id = (select id from entities where key = ?)",
            (m.source,),
        )
        conn.execute("delete from entities where key = ?", (m.source,))

    for r in plan.reclassify:
        conn.execute("update entities set kind = ? where key = ?", (r.new_kind, r.key))

    for m in plan.event_merges:
        conn.execute(
            """insert or ignore into event_entities (event_id, entity_id)
               select ?, entity_id from event_entities where event_id = ?""",
            (m.keep_id, m.drop_id),
        )
        conn.execute("delete from event_entities where event_id = ?", (m.drop_id,))
        conn.execute("delete from events where id = ?", (m.drop_id,))

    for d in plan.drops:
        conn.execute("delete from entities where key = ?", (d.key,))

    for r in plan.repairs:
        # column name comes from our own constant, never from user input
        conn.execute(
            f"update events set {r.field} = ? where id = ?", (r.new, r.event_id)
        )


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        "events": conn.execute("select count(*) from events").fetchone()[0],
        "entities": conn.execute("select count(*) from entities").fetchone()[0],
        "links": conn.execute("select count(*) from event_entities").fetchone()[0],
    }


def _ensure_foreign_keys(conn: sqlite3.Connection) -> None:
    """Cascades must behave identically in the probe and in the real apply."""
    if conn.in_transaction:
        return
    conn.execute("PRAGMA foreign_keys=ON")


def expected_counts(conn: sqlite3.Connection, plan: Plan) -> dict[str, int]:
    """Exact post-state counts, measured by running the plan inside a savepoint.

    Arithmetic over the plan cannot predict this: a merged link may already
    exist on the target, and an event merge lands on links that a previous
    entity merge just created. Rolling the real statements back is the only
    honest preview.
    """
    _ensure_foreign_keys(conn)
    conn.execute("SAVEPOINT plan_probe")
    try:
        _execute_plan(conn, plan)
        after = _counts(conn)
    finally:
        conn.execute("ROLLBACK TO plan_probe")
        conn.execute("RELEASE plan_probe")
    return after


def apply_plan(
    conn: sqlite3.Connection,
    plan: Plan,
    *,
    undo_path=None,
) -> dict[str, int]:
    """Write the plan in one transaction. Returns the post-state counts."""
    if plan.empty:
        return _counts(conn)

    _ensure_foreign_keys(conn)
    before = _counts(conn)
    expected = expected_counts(conn, plan)
    last_link_id = conn.execute("select coalesce(max(id), 0) from event_entities").fetchone()[0]
    last_entity_id = conn.execute("select coalesce(max(id), 0) from entities").fetchone()[0]

    existing_briefs = _briefs(conn)
    undo = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "before": before,
        "expected_after": expected,
        "plan": plan.as_dict(),
        "rows": _undo_snapshot(conn, plan),
        # a re-keyed brief lands on a key that did not exist before; rollback
        # has to remove it or the archive keeps a duplicate deep-dive
        "created_brief_keys": [
            m.target for m in plan.merges if m.brief and m.target not in existing_briefs
        ],
        "reclassified": [{"key": r.key, "old_kind": r.old_kind} for r in plan.reclassify],
    }

    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE")
    try:
        _execute_plan(conn, plan)
        # Verify before committing: a bad plan must leave the file untouched.
        after = _counts(conn)
        if after != expected:
            raise RuntimeError(f"清理后计数与计划不符：期望 {expected}，实际 {after}")
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            raise RuntimeError(f"外键校验失败：{fk[:5]}")
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"integrity_check 失败：{integrity}")
        # links the plan created: every row above the pre-apply high-water mark
        undo["created_link_ids"] = [row[0] for row in conn.execute(
            "select id from event_entities where id > ?", (last_link_id,)
        ).fetchall()]
        # same high-water trick for entities the plan added, so an undo can
        # remove them instead of leaving two orphan rows behind
        undo["created_entity_ids"] = [row[0] for row in conn.execute(
            "select id from entities where id > ?", (last_entity_id,)
        ).fetchall()]
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    if undo_path is not None:
        with open(undo_path, "w", encoding="utf-8") as fh:
            json.dump(undo, fh, ensure_ascii=False, indent=2, default=str)
    return after


def restore_undo(conn: sqlite3.Connection, undo: dict) -> None:
    """Undo a cleanup exactly: new links go away, deleted rows come back."""
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE")
    try:
        created = undo.get("created_link_ids") or []
        for item in undo.get("reclassified") or []:
            conn.execute(
                "update entities set kind = ? where key = ?", (item["old_kind"], item["key"])
            )
        for key in undo.get("created_brief_keys") or []:
            conn.execute("delete from briefs where entity_key = ?", (key,))
        for item in (
            undo.get("repairs")
            or (undo.get("rows") or {}).get("repairs")
            or []
        ):
            conn.execute(
                f"update events set {item['field']} = ? where id = ?",
                (item["old"], item["event_id"]),
            )
        if created:
            conn.execute(
                "delete from event_entities where id in (%s)" % ",".join("?" * len(created)),
                created,
            )
        # rows the plan added go away first, so their links (and any id they
        # occupy) are gone before the snapshot puts the old rows back
        added = undo.get("created_entity_ids") or []
        if added:
            conn.execute(
                "delete from entities where id in (%s)" % ",".join("?" * len(added)),
                added,
            )
        for table in ("entities", "events", "event_entities", "briefs"):
            for row in undo["rows"].get(table, []):
                cols = ", ".join(row)
                marks = ", ".join("?" * len(row))
                conn.execute(f"insert or replace into {table} ({cols}) values ({marks})", list(row.values()))
        for row in undo["rows"].get("event_entities_of_events", []):
            cols = ", ".join(row)
            marks = ", ".join("?" * len(row))
            conn.execute(f"insert or replace into event_entities ({cols}) values ({marks})", list(row.values()))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
