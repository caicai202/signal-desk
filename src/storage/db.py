"""SQLAlchemy models and storage. SQLite by default; swap URL for Postgres in prod."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import (
    Column, DateTime, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, create_engine, event, select,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from ..sources.base import Item


class Base(DeclarativeBase):
    pass


class Entity(Base):
    __tablename__ = "entities"
    id = Column(Integer, primary_key=True)
    key = Column(String(120), unique=True, nullable=False, index=True)  # lowercase name
    slug = Column(String(120), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    kind = Column(String(20), nullable=False, default="company")  # company|person|topic
    description = Column(Text, default="")
    # 0 = curated gazetteer, 1 = confident auto-discovery, 2 = pending review
    derived = Column(Integer, default=0)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class Event(Base):
    __tablename__ = "events"
    id = Column(String(16), primary_key=True)  # hash of URL
    title = Column(String(300), nullable=False)
    url = Column(String(1000), nullable=False, unique=True)
    summary = Column(Text, default="")
    rewritten = Column(Text, default="")  # AI/original value-add
    so_what = Column(Text, default="")  # one-line "why it matters"
    editor_note = Column(Text, default="")  # opinionated editorial take
    image_path = Column(String(300), default="")  # local preview image from original og:image
    source_id = Column(String(80), default="")
    source_name = Column(String(120), default="")
    category = Column(String(40), default="tech")
    published = Column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)
    score = Column(Float, default=0.0)
    status = Column(String(20), default="draft")  # draft|published
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class Brief(Base):
    __tablename__ = "briefs"
    entity_key = Column(String(120), primary_key=True)  # entity.key (lowercase name)
    title = Column(String(200), default="")
    body = Column(Text, default="")  # generated deep-dive, markdown-ish paragraphs
    event_count = Column(Integer, default=0)  # snapshot when generated
    generated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    model = Column(String(60), default="")


class EventEntity(Base):
    __tablename__ = "event_entities"
    id = Column(Integer, primary_key=True)
    event_id = Column(String(16), ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    entity_id = Column(Integer, ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    __table_args__ = (UniqueConstraint("event_id", "entity_id", name="uq_event_entity"),)


class Database:
    def __init__(self, path: Path | str, echo: bool = False):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(
            f"sqlite:///{path}",
            echo=echo,
            connect_args={"check_same_thread": False},
        )
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False)

        # Foreign keys must be ON for every connection the app ever uses.
        # The listener has to be registered BEFORE create_all(): create_all
        # checks a connection out of the pool, and that connection is returned
        # to the pool and reused by later sessions. Registering afterwards left
        # that first connection with PRAGMA foreign_keys = 0, so ON DELETE
        # CASCADE silently did nothing on the connection most sessions got.
        @event.listens_for(self.engine, "connect")
        def _fk_on(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        Base.metadata.create_all(self.engine)
        self.assert_foreign_keys()

    def assert_foreign_keys(self) -> None:
        """Fail loudly if the connection we actually got has FK off.

        A silent 0 here would let a delete orphan hundreds of
        event_entities rows, which is exactly the kind of damage that is hard
        to notice and harder to undo.
        """
        with self.engine.connect() as conn:
            state = conn.exec_driver_sql("PRAGMA foreign_keys").scalar()
        if state != 1:
            raise RuntimeError(
                "SQLite foreign key enforcement is OFF on this connection "
                f"(PRAGMA foreign_keys={state!r}). ON DELETE CASCADE would not "
                "run; refusing to continue."
            )

    def session(self) -> Session:
        return self.SessionLocal()

    def save_items(self, items: list[Item]) -> int:
        """Insert new source items as draft events. Returns number inserted."""
        return len(self.save_items_detailed(items)[0])

    def save_items_detailed(self, items: list[Item]) -> tuple[list[Item], list[Item]]:
        """Insert items, reporting which rows were new and which already existed.

        The run report needs "this URL was already in the archive" as a first
        class outcome, not as `len(items) - inserted`. Returns
        `(inserted_items, existing_items)`, both in input order.
        """
        inserted: list[Item] = []
        existing: list[Item] = []
        with self.session() as s:
            for item in items:
                if s.get(Event, item.id):
                    existing.append(item)
                    continue
                s.add(Event(
                    id=item.id,
                    title=item.title,
                    url=item.url,
                    summary=item.summary,
                    editor_note=item.editor_note,
                    source_id=item.source_id,
                    source_name=item.source_name,
                    category=item.category,
                    published=item.published or datetime.now(timezone.utc),
                    score=item.score,
                    status="draft",
                ))
                inserted.append(item)
            s.commit()
        return inserted, existing

    def ensure_entity(self, name: str, slug: str, kind: str, description: str = "", derived: int = 0) -> Entity:
        """Atomic upsert — tolerates concurrent callers racing on the same name."""
        from sqlalchemy.exc import IntegrityError

        key = name.lower().strip()
        with self.session() as s:
            entity = s.scalar(select(Entity).where(Entity.key == key))
            if entity is None:
                try:
                    entity = Entity(name=name, key=key, slug=slug, kind=kind,
                                    description=description, derived=derived)
                    s.add(entity)
                    s.commit()
                    s.refresh(entity)
                except IntegrityError:
                    s.rollback()
                    entity = s.scalar(select(Entity).where(Entity.key == key))
            elif derived and (entity.derived or 0) > derived:
                # A pending row (2) that is later recognised with a confident
                # shape (1) is promoted, never demoted: curated stays curated.
                entity.derived = derived
                s.commit()
            return entity

    def link(self, event_id: str, entity_ids: list[int]) -> None:
        if not entity_ids:
            return
        with self.session() as s:
            for eid in entity_ids:
                exists = s.scalar(
                    select(EventEntity).where(
                        EventEntity.event_id == event_id,
                        EventEntity.entity_id == eid,
                    )
                )
                if not exists:
                    s.add(EventEntity(event_id=event_id, entity_id=eid))
            s.commit()

    def publish(self, event_id: str, rewritten: str, so_what: str) -> None:
        with self.session() as s:
            event = s.get(Event, event_id)
            if event:
                event.rewritten = rewritten
                event.so_what = so_what
                event.status = "published"
                s.commit()

    def publish_with_note(
        self, event_id: str, rewritten: str, so_what: str, editor_note: str
    ) -> None:
        with self.session() as s:
            event = s.get(Event, event_id)
            if event:
                event.rewritten = rewritten
                event.so_what = so_what
                event.editor_note = editor_note
                event.status = "published"
                s.commit()
