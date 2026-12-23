"""Boas-vindas por WhatsApp: desativada para o paciente, ativa para o médico (2026-12-23)."""
import os
from types import SimpleNamespace
from unittest.mock import patch

from app import create_app
from app.whatsapp_envio import enviar_boas_vindas_whatsapp

app = create_app()


def checar(nome, condicao):
    print(f"[{'OK' if condicao else 'FALHOU'}] {nome}")
    assert condicao, nome


pac = SimpleNamespace(nome="Ana Teste", telefone="+5527999998888")
os.environ.pop("WHATSAPP_BOAS_VINDAS_PACIENTE", None)
with patch("app.whatsapp_envio.enviar_mensagem_whatsapp", return_value=True) as envio:
    checar("Paciente: não envia", enviar_boas_vindas_whatsapp(pac) is False and envio.call_count == 0)
    checar("Paciente com aviso vazio: não envia", enviar_boas_vindas_whatsapp(pac, aviso_extra="  ") is False and envio.call_count == 0)
    checar("Médico (aviso_extra): continua enviando", enviar_boas_vindas_whatsapp(pac, aviso_extra="1) cadastre um preparo") is True and envio.call_count == 1)
    os.environ["WHATSAPP_BOAS_VINDAS_PACIENTE"] = "1"
    enviar_boas_vindas_whatsapp(pac)
    checar("Com WHATSAPP_BOAS_VINDAS_PACIENTE=1 o paciente volta a receber", envio.call_count == 2)
print("TUDO OK")
