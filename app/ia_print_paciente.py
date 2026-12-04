"""Preencher o cadastro de paciente a partir de um PRINT da tela de outro
sistema (pedido do Silvan, 2026-12-02).

A secretária cola/envia a imagem; uma IA que lê imagens devolve nome, CPF, data
de nascimento e telefone; o cadastro abre preenchido PARA CONFERÊNCIA (nada é
salvo aqui). Regras:
- a IA nunca chuta: o que não está legível volta vazio, nunca inventado;
- quem valida é regra fixa, não IA: dígito verificador do CPF, data e telefone;
- a imagem é lida e descartada (não é guardada nem logada).
O modelo é o do ponto "print_paciente" (escolhido pelo dono em /dono); se ele
falhar ou não tiver chave, tentam-se os outros provedores configurados."""
import base64
import json
import logging
import re
from datetime import date, datetime
from types import SimpleNamespace

from app.ia_modelos import CHATGPT, CLAUDE, GEMINI, chamar_texto, modelo_do_ponto, modelo_padrao_do_ponto, provedor_do_modelo
from app.models import formatar_nome_proprio, telefone_incompleto, validar_cpf

logger = logging.getLogger(__name__)

TIPOS_IMAGEM = {"image/png": b"\x89PNG", "image/jpeg": b"\xff\xd8\xff", "image/webp": b"RIFF"}
MAX_BYTES = 6 * 1024 * 1024

SISTEMA = (
    "Você lê prints de telas de sistemas de clínicas e extrai o cadastro de PACIENTES. "
    "Responda SOMENTE com um JSON, sem texto fora dele."
)
PROMPT = """Leia a imagem (print de uma tela de cadastro/agenda de uma clínica) e extraia os dados do PACIENTE.

Responda exatamente neste formato JSON:
{"pacientes": [{"nome": "...", "cpf": "...", "data_nascimento": "DD/MM/AAAA", "telefone": "..."}], "observacao": "..."}

REGRAS (siga todas):
- Copie SOMENTE o que está escrito na imagem. NUNCA invente, complete, adivinhe nem corrija números. Se um dado não aparece ou não está legível, use null.
- Não confunda: o CPF tem 11 dígitos; RG, CNS (cartão SUS), prontuário e número de carteirinha NÃO são CPF.
- Não use o nome do médico, do convênio ou de acompanhante/responsável como nome do paciente.
- Telefone: o de contato do paciente (prefira celular/WhatsApp). Mantenha DDD e dígitos como estão.
- Data de nascimento: só a de nascimento (não a data da consulta nem de cadastro), em DD/MM/AAAA.
- Se houver mais de um paciente na imagem, liste todos em "pacientes".
- Se a imagem não tiver dados de paciente, devolva "pacientes": [] e explique em "observacao"."""


def _digitos(valor):
    return re.sub(r"\D", "", valor or "")


def _data(valor):
    texto = (valor or "").strip()
    for formato in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            continue
    return None


def normalizar_paciente(bruto):
    """Um paciente lido pela IA -> campos prontos para o formulário + avisos.
    Tudo aqui é regra fixa (a IA não valida nada)."""
    avisos = []
    nome = formatar_nome_proprio(str(bruto.get("nome") or "").strip())
    if not nome:
        avisos.append("Nome não encontrado no print.")

    cpf_digitos = _digitos(str(bruto.get("cpf") or ""))
    cpf = ""
    if not cpf_digitos:
        avisos.append("CPF não encontrado no print.")
    elif len(cpf_digitos) != 11:
        avisos.append("O CPF lido não tem 11 dígitos - confira com o print.")
        cpf = cpf_digitos
    elif not validar_cpf(cpf_digitos):
        avisos.append("O CPF lido é inválido (dígito verificador não confere) - confira com o print.")
        cpf = f"{cpf_digitos[:3]}.{cpf_digitos[3:6]}.{cpf_digitos[6:9]}-{cpf_digitos[9:]}"
    else:
        cpf = f"{cpf_digitos[:3]}.{cpf_digitos[3:6]}.{cpf_digitos[6:9]}-{cpf_digitos[9:]}"

    nascimento = _data(str(bruto.get("data_nascimento") or ""))
    nascimento_texto = ""
    if not str(bruto.get("data_nascimento") or "").strip():
        avisos.append("Data de nascimento não encontrada no print.")
    elif not nascimento or nascimento > date.today() or nascimento.year < 1900:
        avisos.append("A data de nascimento lida não parece válida - confira com o print.")
    else:
        nascimento_texto = nascimento.strftime("%d/%m/%Y")

    tel = _digitos(str(bruto.get("telefone") or ""))
    if tel.startswith("55") and len(tel) in (12, 13):
        tel = tel[2:]
    telefone = ""
    if not tel:
        avisos.append("Telefone não encontrado no print.")
    elif telefone_incompleto(tel):
        avisos.append("O telefone lido está incompleto - confira com o print.")
        telefone = tel
    else:
        telefone = f"({tel[:2]}) {tel[2:7]}-{tel[7:]}" if len(tel) == 11 else f"({tel[:2]}) {tel[2:6]}-{tel[6:]}"
    return {"nome": nome, "cpf": cpf, "data_nascimento": nascimento_texto, "telefone": telefone, "avisos": avisos}


def _extrair_json(texto):
    texto = (texto or "").strip()
    if texto.startswith("```"):
        texto = texto.strip("`")
        if texto.lower().startswith("json"):
            texto = texto[4:]
    return json.loads(texto.strip())


def tipo_da_imagem(conteudo):
    """O tipo (mime) pelo início do arquivo, ou None se não for PNG/JPEG/WebP."""
    for mime, assinatura in TIPOS_IMAGEM.items():
        if conteudo.startswith(assinatura) and (mime != "image/webp" or conteudo[8:12] == b"WEBP"):
            return mime
    return None


def _clientes():
    from app.ia_pdf_preparo import _cliente_claude, _cliente_gemini, _cliente_openai

    return {CLAUDE: _cliente_claude, CHATGPT: _cliente_openai, GEMINI: _cliente_gemini}


def _chamar_com_imagem(cliente, nome_modelo, imagem, mime, prompt=None, sistema=None):
    prompt = prompt or PROMPT
    sistema = sistema or SISTEMA
    provedor = provedor_do_modelo(nome_modelo)
    dados = base64.b64encode(imagem).decode()
    if provedor == CLAUDE:
        conteudo = [{"type": "image", "source": {"type": "base64", "media_type": mime, "data": dados}},
                    {"type": "text", "text": prompt}]
        return chamar_texto(cliente, nome_modelo, sistema, [{"role": "user", "content": conteudo}], 1500)
    if provedor == CHATGPT:
        conteudo = [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{dados}"}},
                    {"type": "text", "text": prompt}]
        return chamar_texto(cliente, nome_modelo, sistema, [{"role": "user", "content": conteudo}], 1500)
    from google.genai import types as genai_types

    r = cliente.models.generate_content(
        model=nome_modelo, contents=[genai_types.Part.from_bytes(data=imagem, mime_type=mime), prompt],
        config=genai_types.GenerateContentConfig(system_instruction=sistema, max_output_tokens=4096),
    )
    uso = getattr(r, "usage_metadata", None)
    return SimpleNamespace(texto=(getattr(r, "text", None) or "").strip(), modelo=getattr(r, "model_version", None) or nome_modelo,
                           entrada=getattr(uso, "prompt_token_count", None), saida=getattr(uso, "candidates_token_count", None),
                           provedor=provedor)


def _modelos_a_tentar(ponto="print_paciente"):
    """O modelo escolhido para o ponto e, depois, os outros provedores."""
    tentativas, vistos = [], set()
    for nome in [modelo_do_ponto(ponto), modelo_padrao_do_ponto("pdf_1"), modelo_padrao_do_ponto("pdf_2"),
                 modelo_padrao_do_ponto("pdf_3")]:
        provedor = provedor_do_modelo(nome)
        if provedor and provedor not in vistos:
            vistos.add(provedor)
            tentativas.append(nome)
    return tentativas


def ler_json_do_print(imagem, mime, prompt=None, sistema=None, chave="pacientes", normalizar=normalizar_paciente, ponto="print_paciente"):
    """Lê o print com a IA e devolve (resultado, usos). `chave` é a lista no JSON
    da resposta e `normalizar` trata cada item. `resultado`: {"ok", "itens", "observacao", "erro"}.
    `usos`: uma entrada por chamada que chegou à API (para registrar o custo)."""
    clientes = _clientes()
    usos, ultimo_erro = [], "Nenhuma IA com leitura de imagem está configurada."
    for nome_modelo in _modelos_a_tentar(ponto):
        provedor = provedor_do_modelo(nome_modelo)
        cliente = clientes[provedor]()
        if cliente is None:
            continue
        try:
            r = _chamar_com_imagem(cliente, nome_modelo, imagem, mime, prompt, sistema)
        except Exception:
            logger.exception("Falha ao ler o print com %s", nome_modelo)
            ultimo_erro = "A IA não conseguiu ler o print agora. Tente de novo ou preencha à mão."
            continue
        usos.append({"provedor": provedor, "modelo": r.modelo, "entrada": r.entrada, "saida": r.saida})
        try:
            dados = _extrair_json(r.texto)
            lista = [normalizar(p) for p in (dados.get(chave) or []) if isinstance(p, dict)]
        except Exception:
            logger.warning("Resposta da IA sem JSON válido (%s)", nome_modelo)
            ultimo_erro = "A IA devolveu uma resposta que não deu para entender. Tente de novo."
            continue
        return {"ok": True, "itens": lista, "observacao": str(dados.get("observacao") or "")[:300], "erro": None}, usos
    return {"ok": False, "itens": [], "observacao": "", "erro": ultimo_erro}, usos


def ler_pacientes_do_print(imagem, mime):
    """Devolve (resultado, usos) com `resultado["pacientes"]` (ver ler_json_do_print)."""
    resultado, usos = ler_json_do_print(imagem, mime)
    resultado["pacientes"] = resultado.pop("itens")
    return resultado, usos
