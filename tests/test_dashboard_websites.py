"""Persistence and protected API tests for project-owned website drafts."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

import sellbird.dashboard as dash
import sellbird.agency_advanced as advanced
import sellbird.agency_site_generator as site_generator
from sellbird.models.company import Company
from sellbird.models.client import Client
from sellbird.models.project import Project
from sellbird.models.website import Website, WebsiteVersion
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"


@pytest.fixture
def website_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    db = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "DB_PATH", db)
    monkeypatch.setattr(advanced, "DB", db)
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")

    async def seed():
        state = StateManager(db_path=str(db))
        await state.init_db()
        company_id = await state.add_company(Company(name="Acme", domain="acme.example"))
        client_id = await state.add_client(Client(company_id=company_id, status="active"))
        project_id = await state.add_project(Project(client_id=client_id, name="Website build"))
        return client_id, project_id

    client_id, project_id = asyncio.run(seed())
    return {"token": dash.token_store.get(), "client_id":client_id,"project_id": project_id}


@pytest.fixture
def client(website_env):
    with TestClient(
        dash.app,
        base_url=ORIGIN,
        headers={"Authorization": f"Bearer {website_env['token']}"},
    ) as test_client:
        yield test_client


@pytest.mark.asyncio
async def test_website_versions_are_immutable_and_ordered(tmp_path):
    state = StateManager(db_path=str(tmp_path / "websites.db"))
    await state.init_db()
    company_id = await state.add_company(Company(name="Acme", domain="acme.example"))
    client_id = await state.add_client(Client(company_id=company_id))
    project_id = await state.add_project(Project(client_id=client_id, name="Website build"))
    website_id = await state.create_website(
        Website(project_id=project_id, name="Acme website"),
        {"pages": [{"name": "Home", "component": {"type": "wrapper"}}]},
    )
    v2 = await state.add_website_version(
        website_id, {"pages": [{"name": "Home", "component": {"type": "hero"}}]},
        "Added a hero section",
    )
    assert v2["version"] == 2
    versions = await state.get_website_versions(website_id)
    assert [v["version"] for v in versions] == [2, 1]
    assert versions[0]["project_data"]["pages"][0]["component"]["type"] == "hero"
    assert versions[1]["project_data"]["pages"][0]["component"]["type"] == "wrapper"
    assert (await state.get_website(website_id))["current_version"] == 2


def test_website_api_create_list_and_append_version(client, website_env):
    created = client.post("/api/agency/websites", json={
        "project_id": website_env["project_id"],
        "name": "Acme marketing site",
        "slug": "acme-marketing",
        "project_data": {"pages": [{"name": "Home"}]},
    })
    assert created.status_code == 201
    website = created.json()["website"]
    assert website["project_name"] == "Website build"
    assert website["current_version"] == 1

    listed = client.get("/api/agency/websites?project_id=" + website_env["project_id"])
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [website["id"]]

    saved = client.post(f"/api/agency/websites/{website['id']}/versions", json={
        "project_data": {"pages": [{"name": "Home", "content": "Updated"}]},
        "change_note": "Updated home page",
    })
    assert saved.status_code == 201
    assert saved.json()["version"]["version"] == 2

    versions = client.get(f"/api/agency/websites/{website['id']}/versions")
    assert versions.status_code == 200
    assert [item["version"] for item in versions.json()] == [2, 1]
    assert "project_data" not in versions.json()[0]

    exact = client.get(f"/api/agency/websites/{website['id']}/versions/1")
    assert exact.status_code == 200
    assert exact.json()["project_data"] == {"pages": [{"name": "Home"}]}
    assert client.get(f"/api/agency/websites/{website['id']}/versions/99").status_code == 404


def test_website_api_rejects_invalid_or_unowned_records(client):
    assert client.post("/api/agency/websites", json={
        "project_id": "missing", "name": "Orphan site",
    }).status_code == 404
    assert client.post("/api/agency/websites", json={
        "project_id": "missing", "name": "",
    }).status_code == 400
    assert client.post("/api/agency/websites", json={
        "project_id": "missing", "name": "Unsafe slug", "slug": "../bad",
    }).status_code == 400
    assert client.get("/api/agency/websites/not-real/versions").status_code == 404
    assert client.post("/api/agency/websites/not-real/versions", json={
        "project_data": {"pages": []},
    }).status_code == 404


def test_website_version_rejects_non_json_and_oversized_data():
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        WebsiteVersion(website_id="site-1", project_data={"bad": object()})
    with pytest.raises(ValidationError):
        WebsiteVersion(website_id="site-1", project_data={"html": "x" * 2_000_001})


def test_local_model_website_generation_creates_editable_mult_page_draft(client, website_env, monkeypatch):
    monkeypatch.setattr(site_generator, "generate_site_copy", lambda brief, model: {
        "headline": "A better home search",
        "subheadline": "Local property guidance.",
        "about": "We help buyers and sellers.",
        "services": ["Buying", "Selling", "Valuation"],
        "cta": "Talk to us",
        "contact_heading": "Start a conversation",
    })
    service=client.post("/api/agency/services",json={
        "name":"Local website generation","category":"Web","currency":"USD","price_minor":100000,
    })
    assert service.status_code==200
    assignment=client.post("/api/agency/client-services",json={
        "client_id":website_env["client_id"],"project_id":website_env["project_id"],
        "service_id":service.json()["item"]["id"],
    })
    assert assignment.status_code==200
    run=client.post("/api/agency/work-runs",json={
        "client_id":website_env["client_id"],"project_id":website_env["project_id"],
        "client_service_id":assignment.json()["item"]["id"],
        "run_type":"website","title":"Generated website draft",
    })
    assert run.status_code==200
    run_id=run.json()["run"]["id"]
    response = client.post("/api/agency/websites/generate", json={
        "project_id": website_env["project_id"],"run_id":run_id,
        "name": "Acme property website",
        "slug": "acme-property",
        "model": "qwen2.5:3b",
        "brief": {
            "business_name": "Acme Property",
            "industry": "Real estate",
            "audience": "Home buyers and sellers",
            "description": "A local property agency helping people buy and sell homes.",
            "services": ["Buying", "Selling", "Valuation"],
            "location": "Algiers",
            "contact_email": "hello@acme.example",
        },
    })
    assert response.status_code == 201
    result = response.json()
    assert result["success"] is True
    assert result["website"]["current_version"] == 1
    assert result["model"] == "qwen2.5:3b"
    assert result["run_id"] == run_id
    assert result["artifact_id"]
    linked=client.get(f"/api/agency/work-runs/{run_id}/artifacts").json()["items"]
    assert len(linked)==1
    assert linked[0]["artifact_type"]=="website"
    assert linked[0]["record_id"]==result["website"]["id"]
    versions = client.get(
        f"/api/agency/websites/{result['website']['id']}/versions/1"
    ).json()
    assert [page["name"] for page in versions["project_data"]["pages"]] == [
        "Home", "Services", "About", "Contact"
    ]
    assert "A better home search" in str(versions["project_data"])


def test_local_model_website_generation_reports_missing_local_model(client, website_env, monkeypatch):
    from sellbird.agency_site_generator import LocalModelUnavailable

    def unavailable(brief, model):
        raise LocalModelUnavailable("Ollama is not running.")

    monkeypatch.setattr(site_generator, "generate_site_copy", unavailable)
    response = client.post("/api/agency/websites/generate", json={
        "project_id": website_env["project_id"],
        "name": "Acme site",
        "brief": {
            "business_name": "Acme",
            "industry": "Consulting",
            "description": "A company description.",
            "services": ["Consulting"],
            "contact_email": "hello@acme.example",
        },
    })
    assert response.status_code == 503
    assert "Ollama is not running" in response.json()["message"]





def test_local_model_cannot_invent_or_replace_verified_services(monkeypatch):
    class FakeResponse:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self, limit):
            return json.dumps({
                "message": {"content": json.dumps({
                    "headline": "Headline", "subheadline": "Subheadline",
                    "about": "About", "cta": "Contact",
                    "contact_heading": "Contact us",
                    "services": ["Invented investment product"],
                })}
            }).encode("utf-8")

    class FakeOpener:
        def open(self, request, timeout):
            return FakeResponse()

    monkeypatch.setattr(site_generator, "build_opener", lambda handler: FakeOpener())
    result = site_generator.generate_site_copy({
        "business_name": "Acme", "industry": "Real estate",
        "description": "A property agency.", "services": ["Buying", "Selling"],
        "contact_email": "hello@acme.example",
    })
    assert result["services"] == ["Buying", "Selling"]

def test_local_site_generator_rejects_invalid_contact_before_model_request():
    base = {
        "business_name": "Acme",
        "industry": "Consulting",
        "description": "A consulting business.",
        "services": ["Consulting"],
    }
    for invalid_email in ("not-an-email", "javascript:alert(1)", 'x"><script') :
        with pytest.raises(ValueError, match="valid email"):
            site_generator.generate_site_copy({**base, "contact_email": invalid_email})
    with pytest.raises(ValueError, match="valid public phone"):
        site_generator.generate_site_copy({**base, "contact_phone": "123"})


def test_local_site_generator_requires_verified_business_inputs():
    with pytest.raises(ValueError, match="verified business information"):
        site_generator.generate_site_copy({
            "business_name": "Acme",
            "industry": "Real estate",
            "description": "A property agency.",
            "services": [],
        })

def test_local_model_copy_rejects_missing_fields_instead_of_using_generic_fallbacks():
    with pytest.raises(ValueError, match="incomplete"):
        site_generator._validate_copy({
            "headline": "A real headline",
            "services": ["Verified service"],
        })

    with pytest.raises(ValueError, match="business_name"):
        site_generator.build_project_data(
            {},
            {
                "headline": "Headline", "subheadline": "Subheadline",
                "about": "About", "services": ["Verified service"],
                "cta": "Contact", "contact_heading": "Contact us",
            },
        )

def test_local_site_generator_validates_model_and_builds_text_only_pages():
    with pytest.raises(ValueError):
        site_generator.generate_site_copy({
            "business_name": "Acme", "services": ["Consulting"]
        }, "../not-a-model")
    project = site_generator.build_project_data(
        {"business_name": "Acme", "industry": "Consulting", "description": "A consulting business.", "location": "Dubai", "contact_email": "hello@acme.example"},
        {
            "headline": "Clear headline",
            "subheadline": "A clear introduction.",
            "about": "About the business.",
            "services": ["Consulting", "Implementation"],
            "cta": "Talk to us",
            "contact_heading": "Contact Acme",
        },
    )
    assert [page["name"] for page in project["pages"]] == [
        "Home", "Services", "About", "Contact"
    ]
    assert "tagName" in project["pages"][0]["component"]
    assert project["pages"][0]["component"]["components"][1]["components"][0]["tagName"] == "h1"
    assert "mailto:hello@acme.example" in str(project)
    assert "Add and verify your public contact details" not in str(project)


def test_website_builder_rejects_invalid_or_missing_public_contact_channels():
    copy = {
        "headline": "Headline", "subheadline": "Subheadline",
        "about": "About", "services": ["Consulting"],
        "cta": "Contact", "contact_heading": "Contact us",
    }
    with pytest.raises(ValueError, match="verified public contact"):
        site_generator.build_project_data({"business_name": "Acme", "industry": "Consulting", "description": "A consulting business."}, copy)
    with pytest.raises(ValueError, match="valid email"):
        site_generator.build_project_data({
            "business_name": "Acme", "industry": "Consulting",
            "description": "A consulting business.", "contact_email": "not-an-email",
        }, copy)
    with pytest.raises(ValueError, match="valid public phone"):
        site_generator.build_project_data({
            "business_name": "Acme", "industry": "Consulting",
            "description": "A consulting business.", "contact_phone": "123",
        }, copy)


def test_website_generation_api_requires_verified_public_contact(client, website_env):
    response = client.post("/api/agency/websites/generate", json={
        "project_id": website_env["project_id"],
        "name": "Acme site",
        "brief": {
            "business_name": "Acme", "industry": "Consulting",
            "description": "A company description.",
            "services": ["Consulting"],
        },
    })
    assert response.status_code == 400
    assert "verified public contact" in response.json()["message"]


def test_local_site_generator_builds_a_valid_phone_contact_link():
    project = site_generator.build_project_data(
        {"business_name": "Acme", "industry": "Consulting", "description": "A consulting business.", "contact_phone": "+1 (555) 010-1234"},
        {
            "headline": "Headline", "subheadline": "Subheadline",
            "about": "About", "services": ["Consulting"],
            "cta": "Call us", "contact_heading": "Contact Acme",
        },
    )
    assert "tel:+15550101234" in str(project)


def test_website_draft_is_bound_to_exact_website_run(client,website_env):
    import asyncio
    from sellbird.models.company import Company
    from sellbird.models.client import Client
    from sellbird.models.project import Project
    from sellbird.state import StateManager

    async def seed_other_client():
        state=StateManager(db_path=str(advanced.DB))
        company=await state.add_company(Company(name="Other Website Client",domain="other-web.example"))
        client_id=await state.add_client(Client(company_id=company,status="active"))
        project_id=await state.add_project(Project(client_id=client_id,name="Other site"))
        return client_id,project_id

    other_client_id,other_project_id=asyncio.run(seed_other_client())
    service=client.post("/api/agency/services",json={
        "name":"Website build","category":"Web","currency":"USD","price_minor":100000,
    })
    assert service.status_code==200
    service_id=service.json()["item"]["id"]

    def assign(client_id,project_id):
        result=client.post("/api/agency/client-services",json={
            "client_id":client_id,"project_id":project_id,"service_id":service_id,
        })
        assert result.status_code==200,result.text
        return result.json()["item"]["id"]

    own_client_id=website_env["client_id"]
    assignment_a=assign(own_client_id,website_env["project_id"])
    assignment_b=assign(other_client_id,other_project_id)

    run_a=client.post("/api/agency/work-runs",json={
        "client_id":own_client_id,"project_id":website_env["project_id"],
        "client_service_id":assignment_a,"run_type":"website","title":"Client A website",
    })
    run_b=client.post("/api/agency/work-runs",json={
        "client_id":other_client_id,"project_id":other_project_id,
        "client_service_id":assignment_b,"run_type":"website","title":"Client B website",
    })
    assert run_a.status_code==run_b.status_code==200
    run_a_id=run_a.json()["run"]["id"]
    run_b_id=run_b.json()["run"]["id"]

    created=client.post("/api/agency/websites",json={
        "project_id":website_env["project_id"],"run_id":run_a_id,
        "name":"Client A draft","slug":"client-a-draft",
        "project_data":{"pages":[{"name":"Home","component":{"type":"wrapper"}}]},
    })
    assert created.status_code==201,created.text
    assert created.json()["run_id"]==run_a_id
    assert created.json()["artifact_id"]

    mismatch=client.post("/api/agency/websites",json={
        "project_id":website_env["project_id"],"run_id":run_b_id,
        "name":"Wrong tenant draft","slug":"wrong-tenant",
        "project_data":{"pages":[]},
    })
    assert mismatch.status_code==400

    artifacts_a=client.get(f"/api/agency/work-runs/{run_a_id}/artifacts").json()["items"]
    artifacts_b=client.get(f"/api/agency/work-runs/{run_b_id}/artifacts").json()["items"]
    assert len(artifacts_a)==1 and artifacts_a[0]["artifact_type"]=="website"
    assert artifacts_a[0]["record_id"]==created.json()["website"]["id"]
    assert artifacts_b==[]
