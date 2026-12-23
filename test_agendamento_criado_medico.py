"""Aviso de agendamento criado traz o nome do médico na variável {{3}} (2026-12-23)."""
import datetime as dt
from types import SimpleNamespace
from unittest.mock import patch

from app import create_app
from app.whatsapp_envio import enviar_agendamento_criado_whatsapp

app = create_app()


def checar(nome, condicao):
    print(f"[{'OK' if condicao else 'FALHOU'}] {nome}")
    assert condicao, nome


def ag(medico_nome):
    return SimpleNamespace(paciente=SimpleNamespace(nome="Ana", telefone="+5527999998888"), exame=SimpleNamespace(nome="Colonoscopia"),
                           data_hora=dt.datetime(2026, 12, 25, 8, 0), medico=SimpleNamespace(nome=medico_nome) if medico_nome else None)


def variaveis(agendamento):
    with patch("app.whatsapp_envio.enviar_mensagem_whatsapp", return_value=True) as envio:
        enviar_agendamento_criado_whatsapp(agendamento)
    return envio.call_args.kwargs["content_variables"]


v = variaveis(ag("Silvan Martins"))
checar("Médico entra depois da data, com Dr(a).", v[2] == "25/12/2026 às 08:00 com Dr(a). Silvan Martins. Para começar a tirar dúvidas, digite o seu CPF")
checar("Mantém 3 variáveis e sem quebra de linha", len(v) == 3 and "\n" not in v[2])
checar("Nome que já começa com Dr. não repete", "com Dr. Paulo." in variaveis(ag("Dr. Paulo"))[2] and "Dr(a)." not in variaveis(ag("Dra Lúcia"))[2])
checar("Sem médico: igual ao texto de antes", variaveis(ag(None))[2] == "25/12/2026 às 08:00. Para começar a tirar dúvidas, digite o seu CPF")
print("TUDO OK")
