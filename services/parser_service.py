import re
from typing import Optional
from pydantic import BaseModel, field_validator

class ONUTemplateData(BaseModel):
    contrato: str
    serial: str
    olt: str
    slot: str
    pon: str
    mac: Optional[str] = None
    perfil: Optional[str] = None

    @field_validator("serial")
    @classmethod
    def clean_serial(cls, v: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9]", "", v).upper()
        if len(cleaned) < 8:
            raise ValueError(f"Serial '{v}' inválido. Deve ter pelo menos 8 caracteres alfanuméricos.")
        return cleaned

    @field_validator("contrato")
    @classmethod
    def clean_contrato(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Contrato não pode ser vazio.")
        return cleaned


def parse_onu_template(text: str) -> Optional[ONUTemplateData]:
    """
    Interpreta o texto da mensagem no Telegram e extrai os campos obrigatórios.
    Suporta formatos chave: valor (em múltiplas linhas) ou formato linha única.
    """
    if not text:
        return None

    # Normalizar quebras de linha e espaços
    normalized = text.strip()

    # Dicionário de padrões regex tolerantes
    patterns = {
        "contrato": [
            r"(?:contrato|id_contrato|cli_contrato)[\s:=]+([0-9]+)",
            r"(?:^|\s)#?([0-9]{4,8})(?:\s|$)"  # caso passe só o número do contrato
        ],
        "serial": [
            r"(?:serial|sn|gpon|pon_sn|onu_sn)[\s:=]+([A-Za-z0-9]{8,16})",
            r"\b([A-Z]{4}[0-9A-Fa-f]{8})\b"   # formato clássico 4 letras + 8 hex (HWTC, ZTEG, etc)
        ],
        "olt": [
            r"(?:olt|transmissor|id_olt|id_transmissor)[\s:=]+([A-Za-z0-9\-_.]+)"
        ],
        "slot": [
            r"(?:slot)[\s:=]+([0-9]+)"
        ],
        "pon": [
            r"(?:pon|porta|porta_pon)[\s:=]+([0-9]+)"
        ],
        "mac": [
            r"(?:mac)[\s:=]+([0-9A-Fa-f:]{12,17})"
        ],
        "perfil": [
            r"(?:perfil|profile)[\s:=]+([A-Za-z0-9\-_]+)"
        ]
    }

    extracted = {}

    for field, field_patterns in patterns.items():
        for pat in field_patterns:
            match = re.search(pat, normalized, re.IGNORECASE)
            if match:
                extracted[field] = match.group(1).strip()
                break

    # Campos essenciais obrigatórios
    required = ["contrato", "serial", "olt", "slot", "pon"]
    if not all(k in extracted for k in required):
        return None

    try:
        return ONUTemplateData(**extracted)
    except Exception:
        return None
