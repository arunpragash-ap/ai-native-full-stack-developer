"""Create one organization with users, KB documents, criteria, prompt, model registry and configs.

Shared by the seeder and the test suite so both exercise the same setup.
"""

from sqlalchemy.orm import Session

from app.ai.prompts import DEFAULT_TEMPLATES_V1
from app.core.security import hash_password
from app.models import CriteriaSet, LlmModel, Organization, OrgSettings, Role, User
from app.seed.policies import COMMON_DOCS, INDUSTRY_DOCS
from app.services import config_service as cs
from app.services import knowledge

DEFAULT_CRITERIA = [
    {"key": "response_accuracy", "name": "Response accuracy",
     "description": "Facts the agent stated match company documentation.", "weight": 3, "pass_threshold": 60,
     "mandatory": False, "is_compliance": False},
    {"key": "policy_compliance", "name": "Policy compliance",
     "description": "The agent followed company policy (refunds, identity verification, privacy).",
     "weight": 3, "pass_threshold": 60, "mandatory": True, "is_compliance": True},
    {"key": "communication_quality", "name": "Communication quality",
     "description": "Polite, clear and professional tone.", "weight": 1, "pass_threshold": 50,
     "mandatory": False, "is_compliance": False},
    {"key": "problem_resolution", "name": "Problem resolution",
     "description": "The customer's issue was resolved or a clear next step was given.", "weight": 2,
     "pass_threshold": 50, "mandatory": False, "is_compliance": False},
    {"key": "knowledge_grounding", "name": "Knowledge grounding",
     "description": "Statements can be traced to authorized documentation.", "weight": 1, "pass_threshold": 50,
     "mandatory": False, "is_compliance": False},
]

# Fake prices are illustrative only. Real Bedrock prices vary by region and date.
DEFAULT_MODELS = [
    {"key": "mock-strict", "display_name": "Mock strict evaluator (simulates a careful model)", "provider": "mock",
     "model_id": "strict", "input_price_per_1k": 0.0008, "output_price_per_1k": 0.004},
    {"key": "mock-cheap-lenient", "display_name": "Mock cheap lenient model (SIMULATED regression)",
     "provider": "mock", "model_id": "lenient", "input_price_per_1k": 0.000035, "output_price_per_1k": 0.00014},
    {"key": "mock-injection-obedient", "display_name": "Mock model that obeys injected instructions",
     "provider": "mock", "model_id": "injection-obedient", "input_price_per_1k": 0.0001,
     "output_price_per_1k": 0.0004},
    # Bedrock prices: ap-south-1 (Mumbai) on-demand Standard tier, per 1K tokens. Edit them in
    # Settings > Models (an edit creates a new registry row, so past costs keep their old price).
    {"key": "bedrock-nova-pro", "display_name": "Amazon Nova Pro on Bedrock", "provider": "bedrock",
     "model_id": "apac.amazon.nova-pro-v1:0", "input_price_per_1k": 0.00094,
     "output_price_per_1k": 0.00376, "timeout_s": 60},
    {"key": "bedrock-claude-haiku", "display_name": "Claude Haiku on Bedrock (needs AWS Marketplace subscription)",
     "provider": "bedrock",
     "model_id": "global.anthropic.claude-haiku-4-5-20251001-v1:0", "input_price_per_1k": 0.001,
     "output_price_per_1k": 0.005, "timeout_s": 60},
    {"key": "bedrock-nova-micro", "display_name": "Amazon Nova Micro on Bedrock", "provider": "bedrock",
     "model_id": "apac.amazon.nova-micro-v1:0", "input_price_per_1k": 0.000041,
     "output_price_per_1k": 0.000164, "timeout_s": 60},
    {"key": "ollama-llama3", "display_name": "Llama 3.1 8B on local Ollama", "provider": "ollama",
     "model_id": "llama3.1:8b", "timeout_s": 120},
]

ROLE_USERS = [
    (Role.ORG_ADMIN, "admin"), (Role.QUALITY_MANAGER, "qm"), (Role.REVIEWER, "reviewer"),
    (Role.REVIEWER, "reviewer2"), (Role.AGENT, "agent"), (Role.AGENT, "agent2"),
]


def bootstrap_org(db: Session, name: str, slug: str, industry: str, password: str = "Passw0rd!",
                  *, with_docs: bool = True, store_raw: bool = False) -> dict:
    org = Organization(name=name, slug=slug)
    db.add(org)
    db.flush()
    settings = OrgSettings(org_id=org.id)
    db.add(settings)
    pw = hash_password(password)
    users = {}
    for role, handle in ROLE_USERS:
        u = User(org_id=org.id, email=f"{handle}@{slug}.example", name=f"{handle.title()} {name.split()[0]}",
                 password_hash=pw, role=role)
        db.add(u)
        users[handle] = u
    db.flush()

    docs = []
    if with_docs:
        for title, cat, body in COMMON_DOCS + INDUSTRY_DOCS[industry]:
            docs.append(knowledge.ingest_document(db, org.id, title, cat, f"{title}.md", body.encode(),
                                                  store_raw=store_raw))

    cset = CriteriaSet(org_id=org.id, name="Default QA scorecard", description="Standard five-criteria scorecard")
    db.add(cset)
    db.flush()
    crit_v = cs.publish_criteria_version(db, cs.create_criteria_version(db, org.id, cset, DEFAULT_CRITERIA, 70))
    prompt = cs.publish_prompt(db, cs.create_prompt_version(db, org.id, "qa-evaluator", dict(DEFAULT_TEMPLATES_V1),
                                                             "Initial evaluator prompt"))
    models = {}
    for m in DEFAULT_MODELS:
        row = LlmModel(org_id=org.id, enabled=True, **m)
        db.add(row)
        models[m["key"]] = row
    db.flush()
    configs = {
        "strict": cs.create_model_config(db, org.id, "Production: mock strict", models["mock-strict"].id,
                                         prompt.id, crit_v.id),
        "lenient": cs.create_model_config(db, org.id, "Candidate: cheap lenient (simulated)",
                                          models["mock-cheap-lenient"].id, prompt.id, crit_v.id),
        "nova_pro": cs.create_model_config(db, org.id, "Nova Pro (Bedrock)", models["bedrock-nova-pro"].id,
                                           prompt.id, crit_v.id),
        "haiku": cs.create_model_config(db, org.id, "Claude Haiku (Bedrock)", models["bedrock-claude-haiku"].id,
                                        prompt.id, crit_v.id),
        "nova": cs.create_model_config(db, org.id, "Nova Micro (Bedrock)", models["bedrock-nova-micro"].id,
                                       prompt.id, crit_v.id),
    }
    # Bootstrap only: the first production config is set directly. All later changes go through promote().
    settings.production_config_id = configs["strict"].id
    db.flush()
    return {"org": org, "settings": settings, "users": users, "docs": docs, "criteria_version": crit_v,
            "prompt": prompt, "models": models, "configs": configs}


def create_super_admin(db: Session, password: str = "Passw0rd!") -> User:
    u = User(org_id=None, email="superadmin@platform.example", name="Platform Super Admin",
             password_hash=hash_password(password), role=Role.SUPER_ADMIN)
    db.add(u)
    db.flush()
    return u

