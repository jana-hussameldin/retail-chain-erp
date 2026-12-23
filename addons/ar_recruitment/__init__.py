# tests are NOT imported from here: Odoo discovers the tests/ package on its own, and importing it
# at module load pulls odoo.tests.common into the running server and it logs an error saying so.
from . import controllers
from . import models
