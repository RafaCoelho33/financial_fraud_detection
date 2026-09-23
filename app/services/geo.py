import math
import logging
from datetime import datetime
from typing import Tuple, Union, Dict, Any

logger = logging.getLogger(__name__)

EARTH_RADIUS_KM = 6371.0  # Raio médio da Terra em quilômetros

def parse_timestamp(ts: Union[str, datetime]) -> datetime:
    """Converte string ISO 8601 em objeto datetime caso necessário."""
    if isinstance(ts, datetime):
        return ts
    if isinstance(ts, str):
        # Trata formato ISO (ex: '2026-08-07T18:45:00Z' ou '2026-08-07T18:45:00+00:00')
        clean_ts = ts.replace("Z", "+00:00")
        return datetime.fromisoformat(clean_ts)
    raise ValueError(f"Formato de timestamp inválido: {ts}")

def calculate_haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calcula a distância ortodrômica em quilômetros entre duas coordenadas
    geográficas utilizando a Fórmula de Haversine.
    """
    # Converte graus decimais para radianos
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    # Fórmula de Haversine
    a = (math.sin(delta_phi / 2.0) ** 2 +
         math.cos(phi1) * math.cos(phi2) * (math.sin(delta_lambda / 2.0) ** 2))
    
    # Previne erros de ponto flutuante fora do domínio [-1, 1]
    a = min(1.0, max(0.0, a))
    
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return round(EARTH_RADIUS_KM * c, 2)

def check_impossible_travel(
    last_tx: Dict[str, Any],
    current_tx: Dict[str, Any],
    max_kmh: float = 1000.0
) -> Tuple[bool, float, float]:
    """
    Avalia se o deslocamento entre a transação anterior e a atual viola
    os limites físicos de velocidade (Cenário de Viagem Impossível).
    
    Retorna:
        Tuple[is_impossible: bool, distance_km: float, speed_kmh: float]
    """
    lat1, lon1 = float(last_tx["latitude"]), float(last_tx["longitude"])
    lat2, lon2 = float(current_tx["latitude"]), float(current_tx["longitude"])
    
    distance_km = calculate_haversine_distance(lat1, lon1, lat2, lon2)
    
    time1 = parse_timestamp(last_tx["timestamp"])
    time2 = parse_timestamp(current_tx["timestamp"])
    
    # Diferença temporal em horas
    delta_seconds = abs((time2 - time1).total_seconds())
    delta_hours = delta_seconds / 3600.0
    
    # Caso especial: transações quase instantâneas (< 10 segundos)
    if delta_seconds < 10.0:
        # Se estiverem a mais de 1 km no mesmo intervalo de segundos, é impossível
        if distance_km > 1.0:
            logger.warning(
                f"[FRAUD_DETECTED] Viagem impossível detectada: {distance_km} km em {delta_seconds:.1f}s (locais simultâneos)"
            )
            return True, distance_km, float("inf")
        return False, distance_km, 0.0

    speed_kmh = round(distance_km / delta_hours, 2)
    
    is_impossible = speed_kmh > max_kmh
    if is_impossible:
        logger.warning(
            f"[FRAUD_DETECTED] Viagem impossível detectada: {distance_km} km em {delta_hours:.2f}h (velocidade: {speed_kmh} km/h, limite: {max_kmh} km/h)"
        )
    else:
        logger.info(
            f"Deslocamento viável: {distance_km} km em {delta_hours:.2f}h ({speed_kmh} km/h)"
        )
        
    return is_impossible, distance_km, speed_kmh
