"""Preencher o cadastro do paciente por print (2026-12-02)."""
import io
import json
from types import SimpleNamespace
from unittest.mock import patch

from app import create_app, db
from app.ia_print_paciente import normalizar_paciente, tipo_da_imagem
from app.models import ChamadaIA, Grupo, Paciente

app = create_app()
app.config["WTF_CSRF_ENABLED"] = False


def checar(nome, condicao):
    print(f"[{'OK' if condicao else 'FALHOU'}] {nome}")
    assert condicao, nome


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50

# ---------- regras fixas (sem IA) ----------
ok = normalizar_paciente({"nome": "maria da silva", "cpf": "529.982.247-25", "data_nascimento": "05/03/1980", "telefone": "27999991234"})
checar("Paciente completo: formata tudo e sem avisos", ok == {"nome": "Maria da Silva", "cpf": "529.982.247-25",
       "data_nascimento": "05/03/1980", "telefone": "(27) 99999-1234", "avisos": []})
ruim = normalizar_paciente({"nome": None, "cpf": "123.456.789-00", "data_nascimento": "31/02/1990", "telefone": "9999"})
checar("CPF inválido, data impossível e telefone curto geram avisos",
       len(ruim["avisos"]) == 4 and ruim["data_nascimento"] == "" and ruim["telefone"] == "9999" and ruim["cpf"] == "123.456.789-00")
vazio = normalizar_paciente({})
checar("Nada no print: tudo vazio com 4 avisos, sem inventar", vazio["nome"] == "" and vazio["cpf"] == "" and len(vazio["avisos"]) == 4)
checar("CPF com 10 dígitos é avisado", any("11 dígitos" in a for a in normalizar_paciente({"cpf": "5299822472"})["avisos"]))
checar("Telefone com +55 perde o 55", normalizar_paciente({"telefone": "+55 27 99999-1234"})["telefone"] == "(27) 99999-1234")
checar("Data no futuro é recusada", normalizar_paciente({"data_nascimento": "01/01/2999"})["data_nascimento"] == "")
checar("Tipo da imagem pelo conteúdo", tipo_da_imagem(PNG) == "image/png" and tipo_da_imagem(b"\xff\xd8\xff\xe0abc") == "image/jpeg"
       and tipo_da_imagem(b"RIFFxxxxWEBPzz") == "image/webp" and tipo_da_imagem(b"%PDF-1.4") is None)

# ---------- rota ----------
c = app.test_client()
c.post("/login", data={"email": "secretaria@clinicavitoria.com", "senha": "123456"})
with app.app_context():
    grupo_id = Grupo.query.filter_by(nome="Clínica Vitória").first().id
c.post("/equipe/clinica", data={"clinica_id": str(grupo_id)}, follow_redirects=True)
html = c.get("/equipe/pacientes").get_data(as_text=True)
checar("Botão 'Preencher por print' na janela Novo paciente", "Preencher por print" in html and "/equipe/pacientes/novo/print" in html)
checar("Botão também no formulário de página inteira", "Preencher por print" in c.get("/equipe/pacientes/novo").get_data(as_text=True))


def enviar(conteudo, nome="print.png"):
    return c.post("/equipe/pacientes/novo/print", data={"imagem": (io.BytesIO(conteudo), nome)}, content_type="multipart/form-data")


checar("Sem imagem: 400", c.post("/equipe/pacientes/novo/print").status_code == 400)
checar("Arquivo que não é imagem: 400", enviar(b"%PDF-1.4 abc", "a.pdf").status_code == 400)
checar("Imagem grande demais: 400", enviar(PNG + b"0" * (6 * 1024 * 1024)).status_code == 400)

resposta_ia = json.dumps({"pacientes": [
    {"nome": "JOÃO PEREIRA", "cpf": "529.982.247-25", "data_nascimento": "1975-08-20", "telefone": "(27) 98888-7777"},
    {"nome": "Outra Pessoa", "cpf": None, "data_nascimento": None, "telefone": None}], "observacao": ""})
usos = SimpleNamespace(texto=resposta_ia, modelo="gemini-x", entrada=1200, saida=80, provedor="Gemini")
with app.app_context():
    antes = ChamadaIA.query.filter_by(tipo_uso="print_paciente").count()
    pacientes_antes = Paciente.query.count()
with patch("app.ia_print_paciente._clientes", return_value={"Claude": lambda: None, "ChatGPT": lambda: None, "Gemini": lambda: object()}), \
     patch("app.ia_print_paciente._chamar_com_imagem", return_value=usos):
    r = enviar(PNG)
d = r.get_json()
checar("Lê o print e devolve o primeiro paciente formatado", r.status_code == 200 and d["ok"] and d["paciente"]["nome"] == "João Pereira"
       and d["paciente"]["data_nascimento"] == "20/08/1975" and d["paciente"]["telefone"] == "(27) 98888-7777")
checar("Mais de um paciente no print: avisa", "2 pacientes" in d["paciente"]["avisos"][0])
with app.app_context():
    checar("Custo da chamada registrado", ChamadaIA.query.filter_by(tipo_uso="print_paciente").count() == antes + 1)
    checar("Nada é gravado: nenhum paciente criado", Paciente.query.count() == pacientes_antes)

# falha na 1ª IA, resposta sem JSON na 2ª, sucesso na 3ª
chamadas = []
def falsa(cliente, modelo, imagem, mime, *resto):
    chamadas.append(modelo)
    if len(chamadas) == 1:
        raise RuntimeError("fora do ar")
    if len(chamadas) == 2:
        return SimpleNamespace(texto="não sei", modelo=modelo, entrada=10, saida=2, provedor="ChatGPT")
    return SimpleNamespace(texto='{"pacientes": [], "observacao": "tela de agenda sem paciente"}', modelo=modelo, entrada=10, saida=2, provedor="Claude")
with patch("app.ia_print_paciente._clientes", return_value={"Claude": lambda: object(), "ChatGPT": lambda: object(), "Gemini": lambda: object()}), \
     patch("app.ia_print_paciente._chamar_com_imagem", side_effect=falsa):
    d = enviar(PNG).get_json()
checar("Tenta os outros provedores quando um falha ou devolve lixo", len(chamadas) == 3)
checar("Print sem paciente: mensagem clara, sem inventar", not d["ok"] and "Não encontrei dados de paciente" in d["erro"] and "tela de agenda" in d["erro"])
with patch("app.ia_print_paciente._clientes", return_value={"Claude": lambda: None, "ChatGPT": lambda: None, "Gemini": lambda: None}):
    r = enviar(PNG)
checar("Sem nenhuma IA configurada: erro explicado", r.status_code == 502 and "configurada" in r.get_json()["erro"])

# permissão: quem não administra pacientes não usa
anonimo = app.test_client()
checar("Sem login não usa", anonimo.post("/equipe/pacientes/novo/print").status_code in (302, 401))
print("TUDO OK")
