-- =============================================================================
-- SCRIPT DE CARGA INICIAL (SEEDS) - AMBIENTE DE DESENVOLVIMENTO
-- =============================================================================

INSERT INTO users (id, name, document, metadata)
VALUES (
    'a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11',
    'Cliente Teste Antifraude',
    '12345678901',
    '{"risk_profile": "low", "registered_ip": "177.138.45.12"}'::jsonb
) ON CONFLICT (id) DO NOTHING;
