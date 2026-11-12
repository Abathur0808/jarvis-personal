"""Prueba aislada del endpoint /brain/config para validar el fix del error 422."""
import asyncio
import sys
from pathlib import Path

# Agregar el directorio raíz al path
sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi.testclient import TestClient
from backend.api.main import create_app


def test_brain_config_endpoint():
    """Prueba que el endpoint /brain/config acepta JSON body correctamente."""
    app = create_app()
    
    # Usar context manager para que se ejecute el lifespan y se inicialice app.state.brain
    with TestClient(app) as client:
        # Test 1: POST con JSON válido
        response = client.post(
            "/brain/config",
            json={"provider": "groq", "model": "llama-3.3-70b-versatile", "reason": "Test"}
        )
        
        print(f"Test 1 - POST /brain/config con JSON válido:")
        print(f"  Status: {response.status_code}")
        print(f"  Response: {response.json()}")
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        data = response.json()
        assert data["ok"] is True
        assert data["provider"] == "groq"
        print("  ✓ PASSED")
        
        # Test 2: POST con JSON parcial (solo provider)
        response = client.post(
            "/brain/config",
            json={"provider": "ollama"}
        )
        
        print(f"\nTest 2 - POST /brain/config con provider solo:")
        print(f"  Status: {response.status_code}")
        print(f"  Response: {response.json()}")
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        data = response.json()
        assert data["ok"] is True
        assert data["provider"] == "ollama"
        print("  ✓ PASSED")
        
        # Test 3: POST con JSON inválido (provider no válido)
        response = client.post(
            "/brain/config",
            json={"provider": "invalid_provider"}
        )
        
        print(f"\nTest 3 - POST /brain/config con provider inválido:")
        print(f"  Status: {response.status_code}")
        print(f"  Response: {response.json()}")
        
        assert response.status_code == 400, f"Expected 400, got {response.status_code}"
        print("  ✓ PASSED")
        
        # Test 4: GET /brain/status (verificar que funciona)
        response = client.get("/brain/status")
        
        print(f"\nTest 4 - GET /brain/status:")
        print(f"  Status: {response.status_code}")
        print(f"  Response: {response.json()}")
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        data = response.json()
        assert "provider" in data
        assert "providers" in data
        print("  ✓ PASSED")
        
        # Test 5: GET /brain/models (verificar que funciona)
        response = client.get("/brain/models")
        
        print(f"\nTest 5 - GET /brain/models:")
        print(f"  Status: {response.status_code}")
        print(f"  Response: {response.json()}")
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        data = response.json()
        assert "models" in data
        assert "groq" in data["models"]
        print("  ✓ PASSED")
    
    print("\n" + "="*50)
    print("TODAS LAS PRUEBAS PASARON")
    print("="*50)


if __name__ == "__main__":
    test_brain_config_endpoint()
