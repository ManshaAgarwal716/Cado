"""Explicit working profile, persisted separately from conversation memory."""
import json
import re
from typing import Literal
from pydantic import BaseModel, Field, model_validator
from .db import connection
from .workspace import redact_secrets


class WorkingProfile(BaseModel):
    name: str = Field(default='', max_length=80)
    goals: str = Field(default='', max_length=800)
    work: str = Field(default='', max_length=800)
    skills: str = Field(default='', max_length=300)
    communication: Literal['balanced', 'concise', 'detailed'] = 'balanced'
    working_hours: str = Field(default='', max_length=160)
    priorities: str = Field(default='', max_length=400)
    tools: str = Field(default='', max_length=400)
    boundaries: str = Field(default='', max_length=400)
    expectations: str = Field(default='', max_length=400)
    autonomy: Literal['review', 'workspace', 'trusted'] = 'review'
    use_context: bool = False
    onboarded: bool = False

    @model_validator(mode='after')
    def no_secrets(self):
        for key, value in self.model_dump().items():
            if isinstance(value, str) and redact_secrets(value) != value:
                raise ValueError('Working profile must not contain credentials.')
        return self


def get_profile() -> WorkingProfile:
    with connection() as db:
        row = db.execute('SELECT data FROM working_profile WHERE id = 1').fetchone()
    if not row:
        return WorkingProfile()
    data = json.loads(row['data'])
    return WorkingProfile.model_validate({key: redact_secrets(value) if isinstance(value, str) else value
                                         for key, value in data.items()})


def save_profile(profile: WorkingProfile) -> WorkingProfile:
    with connection() as db:
        db.execute('INSERT INTO working_profile(id, data) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET data = excluded.data',
                   (profile.model_dump_json(),))
    return profile


def reset_profile() -> WorkingProfile:
    # Keep the account usable; the user can explicitly reopen setup.
    return save_profile(WorkingProfile(onboarded=True))


def relevant_context(query: str, kind: str = 'chat') -> dict:
    profile = get_profile()
    if not profile.use_context:
        return {}
    data = profile.model_dump()
    result = {'communication': profile.communication}
    query_terms = set(re.findall(r'\w{3,}', query.lower()))
    relevant_fields = {'coding': {'skills', 'tools', 'expectations'}, 'research': {'expectations'},
                       'general': {'expectations'}, 'chat': set(), 'browser': set()}.get(kind, set())
    if kind != 'chat' and profile.boundaries:
        relevant_fields.add('boundaries')
    if query_terms & {'plan', 'schedule', 'priorities', 'priority', 'day', 'week', 'deadline'}:
        relevant_fields |= {'working_hours', 'priorities', 'goals'}
    if query_terms & {'project', 'career', 'internship', 'study', 'learn', 'skills', 'work'}:
        relevant_fields |= {'goals', 'work', 'skills'}
    scored = []
    for key in ('goals', 'work', 'skills', 'working_hours', 'priorities', 'tools', 'boundaries', 'expectations'):
        value = data[key]
        if not value:
            continue
        overlap = len(query_terms & set(re.findall(r'\w{3,}', value.lower())))
        if overlap or key in relevant_fields:
            scored.append((overlap * 2 + (key in relevant_fields) + (100 if key == 'boundaries' and kind != 'chat' else 0), key, value))
    for _, key, value in sorted(scored, reverse=True)[:3]:
        result[key] = value[:300]
    return result
