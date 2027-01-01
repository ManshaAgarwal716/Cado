"""User-controlled profile settings; validation never echoes private input."""
from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError
from . import profile

router = APIRouter(prefix='/profile', tags=['profile'])


@router.get('')
def get_profile():
    return profile.get_profile()


@router.put('')
async def put_profile(request: Request):
    try:
        value = profile.WorkingProfile.model_validate(await request.json())
    except (ValueError, ValidationError):
        raise HTTPException(422, 'Check profile field lengths and keep credentials out of your profile.') from None
    return profile.save_profile(value)


@router.delete('')
def reset_profile(confirm: bool = False):
    if not confirm:
        raise HTTPException(400, 'Confirm profile reset first.')
    return profile.reset_profile()
