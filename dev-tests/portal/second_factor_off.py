"""
Imported after the portal by the test programs that do not test the second factor (Documentation/adr/0072-second-
factor.md): their server administrators sign in by password alone, as they did before a second factor was required of
every server administrator. Only that requirement is lifted, in this process: an organisation's requirement, the
sign-in's second step for an account that has a second factor and everything else stay as they are.
dev-tests/portal/test_second_factor.py and test_second_factor_e2e.py test the requirement itself.
"""
import secondfactor
import users

_required = secondfactor.required


def required(account, settings=None):
    """secondfactor.required() without the rule for server administrators."""
    if users.is_server_admin(account):
        return False
    return _required(account, settings)


secondfactor.required = required
