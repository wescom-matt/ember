"""The k8s manifest must not let Kubernetes service links clobber Ember's own settings.

A Service named "ember" makes Kubernetes inject EMBER_PORT=tcp://IP:8600 into pods in
that namespace, which overrides the image's EMBER_PORT=8600 and crashes startup.
"""

from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[1] / "k8s" / "ember.yaml"


def test_service_links_are_disabled() -> None:
    text = MANIFEST.read_text()
    assert "kind: Service" in text
    assert "name: ember" in text
    assert "enableServiceLinks: false" in text
