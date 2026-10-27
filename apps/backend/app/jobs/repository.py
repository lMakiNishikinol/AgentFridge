from sqlalchemy import select

from app.jobs.models import Job


def find_task(db, task_id: str, household_id: str):
    return db.scalar(select(Job).where(Job.id == task_id, Job.household_id == household_id))
