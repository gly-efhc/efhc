"""Real PostgreSQL queue deduplication, leasing, fencing and retention."""
from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.crud import ton_verification_jobs_crud as queue

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def queue_factory(integration_session_factory):
    # Isolated test DB; only synthetic queue rows are removed.
    factory = integration_session_factory
    async with factory() as db, db.begin():
        await db.execute(text("DELETE FROM efhc_core.ton_verification_jobs"))
    yield factory
    async with factory() as db, db.begin():
        await db.execute(text("DELETE FROM efhc_core.ton_verification_jobs"))


async def claim(factory, provider="tonapi"):
    async with factory() as db, db.begin():
        return await queue.claim_next(db, provider=provider)


async def finish(factory, job):
    async with factory() as db, db.begin():
        return await queue.finish(db, job_id=job.id, lease_token=job.lease_token)


async def test_duplicate_does_not_reset_pending_leased_or_done(queue_factory):
    factory = queue_factory
    async with factory() as db, db.begin():
        assert await queue.enqueue(db, kind="shop_submission", reference="100")
        assert not await queue.enqueue(
            db, kind="shop_submission", reference="100", priority=20,
        )
    job = await claim(factory)
    assert job is not None and job.priority == 0 and job.attempt_count == 1
    async with factory() as db, db.begin():
        assert not await queue.enqueue(
            db, kind="shop_submission", reference="100", required_provider="toncenter",
        )
        assert await queue.lease_current(db, job_id=job.id, lease_token=job.lease_token)
    assert await finish(factory, job)
    async with factory() as db, db.begin():
        assert not await queue.enqueue(db, kind="shop_submission", reference="100")
        row = (await db.execute(text("""
            SELECT state,priority,attempt_count,required_provider,finished_at
            FROM efhc_core.ton_verification_jobs WHERE id=:id
        """), {"id": job.id})).one()
        assert tuple(row[:4]) == ("done", 0, 1, None)
        assert row[4] is not None
    assert await claim(factory) is None


async def test_concurrent_claims_one_each_provider(queue_factory):
    factory = queue_factory
    async with factory() as db, db.begin():
        for ref in ("101","102","103"):
            assert await queue.enqueue(db, kind="shop_submission", reference=ref)
    first,second = await asyncio.gather(claim(factory),claim(factory))
    jobs = [item for item in (first,second) if item is not None]
    assert len(jobs) == 1
    assert await claim(factory) is None
    other = await claim(factory,"toncenter")
    assert other is not None and other.id != jobs[0].id
    assert await claim(factory,"toncenter") is None
    assert await finish(factory,jobs[0])
    assert await claim(factory) is not None


async def test_expiry_reclaims_and_fences_old_worker(queue_factory):
    factory = queue_factory
    async with factory() as db, db.begin():
        assert await queue.enqueue(db, kind="deposit_submission", reference="88:123456")
    old = await claim(factory)
    assert old is not None
    async with factory() as db, db.begin():
        await db.execute(text("""
            UPDATE efhc_core.ton_verification_jobs
            SET lease_until=clock_timestamp()-INTERVAL '1 second'
            WHERE id=:id
        """), {"id":old.id})
        assert not await queue.lease_current(db,job_id=old.id,lease_token=old.lease_token)
        assert not await queue.finish(db,job_id=old.id,lease_token=old.lease_token)
        assert not await queue.retry(db,job_id=old.id,lease_token=old.lease_token)
    current = await claim(factory,"toncenter")
    assert current is not None and current.id == old.id
    assert current.lease_token != old.lease_token and current.attempt_count == 2
    async with factory() as db, db.begin():
        assert not await queue.finish(db,job_id=old.id,lease_token=old.lease_token)
        assert not await queue.retry(db,job_id=old.id,lease_token=old.lease_token)
        assert not await queue.finish(db,job_id=current.id,lease_token=uuid4())
        assert await queue.lease_current(db,job_id=current.id,lease_token=current.lease_token)
    assert await finish(factory,current)


async def test_required_provider_priority_aging_and_retry_due(queue_factory):
    factory = queue_factory
    async with factory() as db, db.begin():
        assert await queue.enqueue(db,kind="provider_history",
            reference="toncenter:123456",required_provider="toncenter",priority=20)
        await db.execute(text("""
            UPDATE efhc_core.ton_verification_jobs
            SET created_at=clock_timestamp()-INTERVAL '11 minutes'
            WHERE kind='provider_history'
        """))
        assert await queue.enqueue(db,kind="provider_recent",reference="123456")
    history = await claim(factory,"toncenter")
    assert history is not None and history.kind == "provider_history"
    recent = await claim(factory,"tonapi")
    assert recent is not None and recent.kind == "provider_recent"
    async with factory() as db, db.begin():
        assert await queue.retry(db,job_id=history.id,lease_token=history.lease_token,
                                 delay_seconds=60)
    assert await claim(factory,"toncenter") is None
    async with factory() as db, db.begin():
        await db.execute(text("""
            UPDATE efhc_core.ton_verification_jobs SET due_at=clock_timestamp()-INTERVAL '1 second'
            WHERE id=:id
        """),{"id":history.id})
    assert await finish(factory,recent)
    assert await claim(factory,"tonapi") is None
    again = await claim(factory,"toncenter")
    assert again is not None and again.id == history.id and again.attempt_count == 2
    assert await finish(factory,again)


async def test_retention_deletes_only_completed_older_than_48_hours(queue_factory):
    factory = queue_factory
    async with factory() as db, db.begin():
        for ref in ("201","202","203"):
            assert await queue.enqueue(db,kind="payout_verification",reference=ref)
    first=await claim(factory);assert first is not None
    assert await finish(factory,first)
    second=await claim(factory);assert second is not None
    assert await finish(factory,second)
    async with factory() as db, db.begin():
        await db.execute(text("""
            UPDATE efhc_core.ton_verification_jobs
            SET finished_at=clock_timestamp()-INTERVAL '49 hours' WHERE id=:id
        """),{"id":first.id})
        await db.execute(text("""
            UPDATE efhc_core.ton_verification_jobs
            SET finished_at=clock_timestamp()-INTERVAL '47 hours' WHERE id=:id
        """),{"id":second.id})
        await db.execute(text("""
            UPDATE efhc_core.ton_verification_jobs
            SET created_at=clock_timestamp()-INTERVAL '72 hours' WHERE state='pending'
        """))
        assert await queue.purge_completed(db)==1
        rows=(await db.execute(text("""
            SELECT reference,state FROM efhc_core.ton_verification_jobs ORDER BY reference
        """))).all()
        assert [tuple(row) for row in rows]==[("202","done"),("203","pending")]


async def test_canonical_references_and_database_lease_uniqueness(queue_factory):
    factory=queue_factory
    async with factory() as db, db.begin():
        for kind,reference,provider in (
            ("shop_submission","0001",None),("shop_submission","0",None),
            ("deposit_submission","88",None),("deposit_submission","88:0",None),
            ("provider_recent","123","tonapi"),("provider_history","tonapi:123","toncenter"),
            ("provider_history","tonapi:123",None),("payout_verification","wallet:secret",None),
        ):
            with pytest.raises(ValueError):
                await queue.enqueue(db,kind=kind,reference=reference,required_provider=provider)
        assert await queue.enqueue(db,kind="shop_submission",reference="301")
        assert await queue.enqueue(db,kind="shop_submission",reference="302")
    leased=await claim(factory);assert leased is not None
    async with factory() as db:
        with pytest.raises(IntegrityError):
            await db.execute(text("""
                UPDATE efhc_core.ton_verification_jobs
                SET state='leased',leased_provider='tonapi',lease_token=:token,
                    lease_until=clock_timestamp()+INTERVAL '1 minute'
                WHERE reference='302'
            """),{"token":uuid4()})
        await db.rollback()

async def test_scoped_claim_open_job_and_pending_live_promotion(queue_factory):
    factory=queue_factory
    async with factory() as db, db.begin():
        assert await queue.enqueue(db,kind="provider_reconcile",reference="123456",priority=10)
        assert await queue.has_open_job(db,kind="provider_reconcile")
        assert await queue.enqueue(db,kind="inbox_retry",reference="123456",priority=10)
        assert await queue.has_open_job(db,kind="inbox_retry")
        assert await queue.enqueue(db,kind="provider_history",reference="toncenter:123456",
            required_provider="toncenter",priority=20)
        assert await queue.has_open_job(db,kind="provider_history",required_provider="toncenter")
        assert not await queue.has_open_job(db,kind="provider_history",required_provider="tonapi")
        assert await queue.enqueue(db,kind="shop_submission",reference="401",priority=10)
        await db.execute(text("""
            UPDATE efhc_core.ton_verification_jobs SET due_at=clock_timestamp()+INTERVAL '1 hour'
            WHERE kind='shop_submission'
        """))
        before=(await db.execute(text("""
            SELECT due_at,updated_at FROM efhc_core.ton_verification_jobs
            WHERE kind='shop_submission'
        """))).one()
        assert not await queue.enqueue(db,kind="shop_submission",reference="401",priority=10)
        assert (await db.execute(text("""
            SELECT due_at,updated_at FROM efhc_core.ton_verification_jobs
            WHERE kind='shop_submission'
        """))).one()==before
        assert await queue.enqueue(db,kind="shop_submission",reference="401",priority=0)
        with pytest.raises(ValueError):
            await queue.claim_next(db,provider="tonapi",kinds=())
        with pytest.raises(ValueError):
            await queue.claim_next(db,provider="tonapi",kinds=("shop_submission","shop_submission"))
    async with factory() as db, db.begin():
        job=await queue.claim_next(db,provider="tonapi",kinds=("shop_submission",))
        assert job is not None and job.kind=="shop_submission" and job.priority==0
        assert await queue.has_open_job(db,kind="shop_submission")
    assert await finish(factory,job)
    async with factory() as db, db.begin():
        assert not await queue.has_open_job(db,kind="shop_submission")
        assert not await queue.enqueue(db,kind="shop_submission",reference="401",priority=0)
        assert await queue.claim_next(db,provider="tonapi",kinds=("shop_submission",)) is None
        assert await queue.has_open_job(db,kind="provider_reconcile")


async def test_generic_provider_fallback_grace_and_fixed_scope(queue_factory):
    factory=queue_factory
    async with factory() as db, db.begin():
        assert await queue.enqueue(db,kind="payout_verification",reference="501")
    first=await claim(factory,"toncenter");assert first is not None
    async with factory() as db, db.begin():
        assert await queue.retry(db,job_id=first.id,lease_token=first.lease_token,
                                 delay_seconds=1,next_provider="tonapi")
        await db.execute(text("""
            UPDATE efhc_core.ton_verification_jobs
            SET due_at=clock_timestamp()-INTERVAL '1 second' WHERE id=:id
        """),{"id":first.id})
    assert await claim(factory,"toncenter") is None
    other=await claim(factory,"tonapi")
    assert other is not None and other.id==first.id and other.leased_provider=="tonapi"
    async with factory() as db, db.begin():
        assert await queue.retry(db,job_id=other.id,lease_token=other.lease_token,
                                 delay_seconds=1,next_provider="toncenter")
        await db.execute(text("""
            UPDATE efhc_core.ton_verification_jobs
            SET due_at=clock_timestamp()-INTERVAL '11 seconds' WHERE id=:id
        """),{"id":other.id})
    late=await claim(factory,"tonapi")
    assert late is not None and late.id==other.id
    assert await finish(factory,late)
    async with factory() as db, db.begin():
        assert await queue.enqueue(db,kind="provider_history",reference="toncenter:123456",
            required_provider="toncenter",priority=20)
    fixed=await claim(factory,"toncenter");assert fixed is not None
    async with factory() as db, db.begin():
        assert await queue.retry(db,job_id=fixed.id,lease_token=fixed.lease_token,
                                 delay_seconds=1,next_provider="tonapi")
        await db.execute(text("""
            UPDATE efhc_core.ton_verification_jobs
            SET due_at=clock_timestamp()-INTERVAL '1 second' WHERE id=:id
        """),{"id":fixed.id})
    assert await claim(factory,"tonapi") is None
    fixed_again=await claim(factory,"toncenter")
    assert fixed_again is not None and fixed_again.required_provider=="toncenter"

async def test_direct_deposit_distinct_technical_callbacks_and_created_at(queue_factory):
    factory=queue_factory
    first_ref="88:"+"a"*32
    second_ref="88:"+"b"*32
    async with factory() as db, db.begin():
        assert await queue.enqueue(db,kind="deposit_submission",reference=first_ref)
        assert not await queue.enqueue(db,kind="deposit_submission",reference=first_ref)
        for invalid in ("88:"+"A"*32,"88:"+"a"*31,"88:0","088:"+"b"*32):
            with pytest.raises(ValueError):
                await queue.enqueue(db,kind="deposit_submission",reference=invalid)
    first=await claim(factory);assert first is not None
    async with factory() as db, db.begin():
        stored=(await db.execute(text("""
            SELECT created_at FROM efhc_core.ton_verification_jobs WHERE id=:id
        """),{"id":first.id})).scalar_one()
        assert first.created_at==stored
        assert first.created_at.tzinfo is not None
    assert await finish(factory,first)
    async with factory() as db, db.begin():
        # Same owner, distinct server-computed technical callback reference;
        # terminal prior work does not suppress a new legitimate callback.
        assert await queue.enqueue(db,kind="deposit_submission",reference=second_ref)
        assert not await queue.enqueue(db,kind="deposit_submission",reference=first_ref)
        assert not await queue.enqueue(db,kind="deposit_submission",reference=second_ref)
    second=await claim(factory);assert second is not None
    assert second.reference==second_ref and second.id!=first.id
    assert first.created_at<=second.created_at
