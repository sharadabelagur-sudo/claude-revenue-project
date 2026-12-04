"""Root route: ``/`` redirects to ``/signup``."""

from nicegui.testing import User


async def test_root_responds_with_redirect_to_signup(user: User) -> None:
    response = await user.http_client.get('/', follow_redirects=False)
    assert response.status_code in (302, 303, 307)
    assert response.headers['location'] == '/signup'


async def test_opening_root_lands_on_signup_page(user: User) -> None:
    await user.open('/')
    await user.should_see('Create an account')
