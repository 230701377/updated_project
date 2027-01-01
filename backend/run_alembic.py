import os
from alembic.config import Config
from alembic import command
alembic_cfg = Config("alembic.ini")
command.revision(alembic_cfg, autogenerate=True, message="add auth_user_id")
command.upgrade(alembic_cfg, "head")
