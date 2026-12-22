"""Locust load testing configuration for DarAgent public API endpoints.

Only real, unauthenticated endpoints are exercised here so the load test
measures application latency rather than expected 401/404/422 responses from
unseeded users or nonexistent routes.
"""

from locust import HttpUser, between, task


class AnonymousUser(HttpUser):
    """Simulate anonymous users hitting public endpoints."""

    wait_time = between(1, 3)
    weight = 3

    @task(5)
    def health_check(self):
        """Test health endpoint."""
        self.client.get("/health")

    @task(3)
    def list_templates(self):
        """Test templates listing."""
        self.client.get("/api/v1/templates")

    @task(2)
    def public_gallery(self):
        """Test public gallery listing."""
        self.client.get("/api/v1/gallery/public")

    @task(1)
    def relationship_subtypes(self):
        """Test public relationship subtypes."""
        self.client.get("/api/v1/relationship-context/subtypes")
