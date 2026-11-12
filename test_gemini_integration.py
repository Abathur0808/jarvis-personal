"""Test de integración de Gemini con mock."""

import asyncio
from unittest.mock import AsyncMock, patch
from backend.brain.providers.gemini import GeminiProvider
from backend.brain.providers.ollama import ProviderError


async def test_gemini_provider_mock():
    """Test del GeminiProvider con mock de la API."""
    provider = GeminiProvider(model="gemini-2.0-flash-exp")
    
    # Mock del cliente de Gemini
    mock_client = AsyncMock()
    mock_response = AsyncMock()
    mock_response.candidates = [AsyncMock()]
    mock_response.candidates[0].content.parts = [AsyncMock(text="Hola, soy Gemini")]
    mock_response.usage_metadata = AsyncMock()
    mock_response.usage_metadata.prompt_token_count = 10
    mock_response.usage_metadata.candidates_token_count = 5
    mock_response.usage_metadata.total_token_count = 15
    
    mock_client.aio.models.generate_content = AsyncMock(return_value=mock_response)
    provider._client = mock_client
    
    # Test de generate
    result = await provider.generate(
        [{"role": "user", "content": "Hola"}],
        system="Eres JARVIS",
        max_tokens=100
    )
    
    assert result == "Hola, soy Gemini"
    assert provider.last_stats["total_tokens"] == 15
    print("✓ Test de generate exitoso")
    
    # Test de generate_stream
    async def mock_stream():
        yield AsyncMock(text="Hola")
        yield AsyncMock(text=", soy")
        yield AsyncMock(text=" Gemini")
    
    mock_client.aio.models.generate_content_stream = AsyncMock(return_value=mock_stream())
    
    chunks = []
    async for chunk in provider.generate_stream(
        [{"role": "user", "content": "Hola"}],
        system="Eres JARVIS",
        max_tokens=100
    ):
        chunks.append(chunk)
    
    assert "".join(chunks) == "Hola, soy Gemini"
    print("✓ Test de generate_stream exitoso")


async def test_gemini_provider_no_key():
    """Test del GeminiProvider sin API key."""
    provider = GeminiProvider(model="gemini-2.0-flash-exp")
    
    # Simular que no hay API key
    with patch('backend.brain.providers.gemini.get_secret', return_value=None):
        try:
            await provider.generate([{"role": "user", "content": "Hola"}])
            assert False, "Debería haber lanzado ProviderError"
        except ProviderError as e:
            assert "falta la API key" in str(e)
            print("✓ Test de API key faltante exitoso")


async def test_brain_manager_with_gemini():
    """Test del BrainManager con Gemini."""
    from backend.core.config import BrainConfig
    from backend.brain.manager import BrainManager
    
    config = BrainConfig(
        provider="gemini",
        gemini_model="gemini-2.0-flash-exp"
    )
    
    brain = BrainManager(config)
    assert brain.active_provider_name == "gemini"
    assert "gemini" in brain.provider_names
    print("✓ Test de BrainManager con Gemini exitoso")


if __name__ == "__main__":
    asyncio.run(test_gemini_provider_mock())
    asyncio.run(test_gemini_provider_no_key())
    asyncio.run(test_brain_manager_with_gemini())
    print("\n✅ Todos los tests pasaron")
