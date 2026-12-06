"""Las lecturas no fallan si otra solicitud escribe a la vez (hallazgo de la prueba de carga k6).

Los endpoints síncronos corren en un threadpool: mientras una solicitud recorre un diccionario,
otra puede insertar en él. Para reproducirlo de forma determinista, el filtro de la lectura
dispara una escritura concurrente a mitad del recorrido.
"""

from app.models.entities import Conversation, Order, Store
from app.models.repositories import ConversationRepository, OrderRepository, StoreRepository


class WriterDuringRead:
    """Entidad cuyo atributo de filtro inserta otra entidad, como lo haría otro hilo."""

    def __init__(self, write, **attrs):
        self._write = write
        self._attrs = attrs

    def __getattr__(self, name):
        if self._write is not None:
            write, self._write = self._write, None
            write()
        return self._attrs[name]


def test_conversation_list_tolerates_concurrent_insert(seeded_db):
    repo = ConversationRepository(seeded_db)
    seeded_db.conversations["intruder"] = WriterDuringRead(
        lambda: repo.add(Conversation(store_id="tienda-demo")),
        store_id="tienda-moda",
        escalated=False,
    )
    assert len(repo.list(store_id="tienda-moda")) == 1


def test_order_lookups_tolerate_concurrent_insert(seeded_db):
    repo = OrderRepository(seeded_db)

    def new_order():
        repo.add(Order(store_id="tienda-demo", code="9999", customer_email="a@b.co", total=1))

    seeded_db.orders["intruder"] = WriterDuringRead(new_order, store_id="x", code="0")
    assert repo.list_by_store("tienda-demo")
    seeded_db.orders["intruder2"] = WriterDuringRead(new_order, store_id="x", code="0")
    assert repo.get_by_code("tienda-demo", "1001") is not None


def test_store_lookup_tolerates_concurrent_insert(seeded_db):
    repo = StoreRepository(seeded_db)
    seeded_db.stores["intruder"] = WriterDuringRead(
        lambda: repo.add(Store(id="nueva", name="Nueva", domain="nueva.co")),
        domain="intruder.co",
    )
    assert repo.get_by_domain("no-existe.co") is None
