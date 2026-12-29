"""Owner-scoped organization IDs. Project card binding grants no access."""

from pydantic import Field

from .projects import ROLES, Key, Model, Name, find, now, require, uid

# Some construction participants are discovered during import rather than
# offered as the user's own role. This describes a card, not a permission.
CARD_ROLES = frozenset(ROLES) | {"Подрядчик", "Застройщик", "Технический заказчик", "Инвестор"}
LIMIT = 500


class Create(Model):
    name: Name


class Rename(Create):
    version: int = Field(ge=1)


class Binding(Model):
    organization: Key
    role: str = Field(max_length=80)
    version: int = Field(ge=0)


def listed(con, owner):
    return [
        dict(row)
        for row in con.execute(
            "SELECT id,name,version,created FROM organizations WHERE owner=? ORDER BY name,id",
            (owner,),
        )
    ]


def get(con, owner, key):
    row = con.execute(
        "SELECT id,name,version,created FROM organizations WHERE owner=? AND id=?",
        (owner, key),
    ).fetchone()
    require(row, "Организация не найдена", 404)
    return dict(row)


def create(con, owner, data):
    require(
        con.execute(
            "SELECT count(*) FROM organizations WHERE owner=?", (owner,)
        ).fetchone()[0]
        < LIMIT,
        "Достигнут лимит организаций",
    )
    key = uid()
    con.execute(
        "INSERT INTO organizations(id,owner,name,version,created) VALUES (?,?,?,1,?)",
        (key, owner, data.name, now()),
    )
    return get(con, owner, key)


def rename(con, owner, key, data):
    organization = get(con, owner, key)
    require(
        organization["version"] == data.version,
        "Организация изменена. Обновите список.",
        409,
    )
    con.execute(
        "UPDATE organizations SET name=?,version=version+1 WHERE owner=? AND id=?",
        (data.name, owner, key),
    )
    return get(con, owner, key)


def bindings(con, owner, pid):
    return [
        dict(row)
        for row in con.execute(
            """SELECT b.block,b.organization,b.role,o.name,o.version AS organizationVersion
            FROM project_organization_bindings b
            JOIN organizations o ON o.owner=b.owner AND o.id=b.organization
            WHERE b.owner=? AND b.project=? ORDER BY b.block""",
            (owner, pid),
        )
    ]


def current(con, owner, pid, block):
    return con.execute(
        """SELECT organization,role FROM project_organization_bindings
        WHERE owner=? AND project=? AND block=?""",
        (owner, pid, block),
    ).fetchone()


def expect_version(p, version):
    require(p["version"] == version, "Схема проекта изменена. Обновите её.", 409)


def bind(con, owner, p, key, data):
    expect_version(p, data.version)
    card = find(p["blocks"], key)
    require(
        card["type"] == "organization" and card["kind"] in CARD_ROLES,
        "Выберите карточку участника строительства с установленной ролью",
    )
    require(card["kind"] == data.role, "Роль карточки изменилась. Обновите схему.", 409)
    get(con, owner, data.organization)
    existing = current(con, owner, p["id"], key)
    if existing:
        require(
            existing["organization"] == data.organization
            and existing["role"] == data.role,
            "Сначала отключите существующую привязку организации",
            409,
        )
        return
    con.execute(
        """INSERT INTO project_organization_bindings
        (project,block,owner,organization,role) VALUES (?,?,?,?,?)""",
        (p["id"], key, owner, data.organization, card["kind"]),
    )


def unbind(con, owner, p, key, version):
    expect_version(p, version)
    require(
        current(con, owner, p["id"], key),
        "Привязка организации не найдена",
        404,
    )
    con.execute(
        "DELETE FROM project_organization_bindings WHERE owner=? AND project=? AND block=?",
        (owner, p["id"], key),
    )


def before_card_update(con, owner, p, card):
    bound = current(con, owner, p["id"], card.id)
    if bound:
        require(
            card.type == "organization" and card.kind == bound["role"],
            "Сначала отключите привязку организации перед изменением её роли",
            409,
        )


def before_card_remove(con, owner, p, key):
    require(
        not current(con, owner, p["id"], key),
        "Сначала отключите привязку организации",
        409,
    )
