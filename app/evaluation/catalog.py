"""Ready agents and contract tools.

Agent prompts live in catalog_agents. Company settings (a copy of the prompt,
extra rules, tool endpoints) live on company_agent_bindings and are not shared.
Tool names match AIP-Service docs/hotel-api/openapi-v1.yaml.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import CatalogAgent


@dataclass(frozen=True)
class CatalogAgentSeed:
    key: str
    title: str
    prompt: str


READY_AGENTS: tuple[CatalogAgentSeed, ...] = (
    CatalogAgentSeed(
        key="communication",
        title="İletişim",
        prompt=(
            "Bu ajan yalnızca iletişimi değerlendirir: karşılama ve tanıtım, nezaket ve açıklık, "
            "görüşmenin kapanışı.\n"
            "Fiyatın doğruluğu, prosedür adımları, satış denemesi ve talebin çözülüp çözülmediği "
            "bu ajanın konusu değildir.\n"
            "Her kriter için 0–5 puan ver. Gerekçeyi Türkçe, somut ve en fazla iki cümle yaz."
        ),
    ),
    CatalogAgentSeed(
        key="product",
        title="Ürün ve fiyat",
        prompt=(
            "Bu ajan yalnızca ürün, fiyat ve koşulların doğruluğunu değerlendirir.\n"
            "Temsilcinin söylediği oda, fiyat, iptal ve ödeme koşullarını şirketin ürün verisiyle karşılaştır.\n"
            "Veri yoksa puan verme. İletişim üslubu, satış çabası ve prosedür sırası bu ajanın konusu değildir."
        ),
    ),
    CatalogAgentSeed(
        key="procedure",
        title="Prosedür",
        prompt=(
            "Bu ajan yalnızca zorunlu prosedür adımlarının izlenip izlenmediğini değerlendirir.\n"
            "Şirketin prosedür listesindeki adımlar görüşmede geçmelidir. Atlanan zorunlu adımı gerekçede yaz.\n"
            "Fiyat doğruluğu ve üslup bu ajanın konusu değildir."
        ),
    ),
    CatalogAgentSeed(
        key="sales",
        title="Satış",
        prompt=(
            "Bu ajan yalnızca satış davranışını değerlendirir: ihtiyaç sorma, uygun alternatifi önerme "
            "ve kararı zorlamadan netleştirme.\n"
            "Müşterinin istemediği ürünü ısrarla dayatmak puanı düşürür.\n"
            "Karşılama üslubu ve fiyatın doğruluğu bu ajanın konusu değildir."
        ),
    ),
    CatalogAgentSeed(
        key="resolution",
        title="Çözüm",
        prompt=(
            "Bu ajan yalnızca talebin çözülüp çözülmediğini değerlendirir.\n"
            "Müşterinin sorduğu şey yanıtlandı mı, eksik kaldıysa ne kaldı, sonraki adım söylendi mi.\n"
            "Çözüm görüşmede yoksa bunu gerekçede yaz. Üslup ve fiyat doğruluğu bu ajanın konusu değildir."
        ),
    ),
)

READY_TOOLS: tuple[dict[str, str], ...] = (
    {"key": "get_product", "title": "Ürün bilgisi"},
    {"key": "get_availability", "title": "Müsaitlik ve fiyat"},
    {"key": "get_procedure", "title": "Prosedür adımları"},
)

TOOL_KEYS = tuple(item["key"] for item in READY_TOOLS)


def seed_catalog(session: Session) -> None:
    existing = set(session.scalars(select(CatalogAgent.key)).all())
    for position, item in enumerate(READY_AGENTS):
        if item.key in existing:
            continue
        session.add(
            CatalogAgent(key=item.key, title=item.title, prompt=item.prompt, position=position)
        )
    session.flush()
