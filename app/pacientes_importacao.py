"""Importar vários pacientes de uma vez (pedido do Silvan, 2026-12-04).

Duas origens, a mesma tela de conferência (nada é gravado antes de a
secretária conferir e confirmar):
- planilha Excel/CSV com Nome, CPF, Telefone, Data de nascimento (sem IA);
- print/PDF com uma lista de pacientes lido pela IA (ia_print_paciente).
Aqui só se LÊ o arquivo; a validação e a gravação ficam em routes_medico."""
import csv
import io
import re
from datetime import date, datetime

from app.faq_engine import normalizar

MAX_LINHAS = 500
MAX_BYTES = 2 * 1024 * 1024

_NOMES_COLUNA = {
    "nome": ("nome", "paciente", "nome do paciente", "nome completo"),
    "cpf": ("cpf",),
    "telefone": ("telefone", "celular", "whatsapp", "fone", "telefone whatsapp", "telefone celular"),
    "data_nascimento": ("data de nascimento", "data nascimento", "nascimento", "nasc", "data nasc", "dt nascimento", "dt nasc"),
}


class ErroImportacao(Exception):
    pass


def _texto_da_celula(valor, campo):
    """Texto de uma célula do Excel. Datas viram DD/MM/AAAA; CPF/telefone gravados
    como NÚMERO perdem o zero à esquerda (o CPF é completado a 11 dígitos; a
    conferência valida o dígito verificador)."""
    if valor is None:
        return ""
    if isinstance(valor, (datetime, date)):
        return valor.strftime("%d/%m/%Y")
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    texto = str(valor).strip()
    if campo == "cpf" and isinstance(valor, int) and 9 <= len(texto) < 11:
        texto = texto.zfill(11)
    return texto


def _linhas_do_arquivo(conteudo, nome):
    nome = (nome or "").lower()
    if nome.endswith(".xlsx"):
        from openpyxl import load_workbook

        try:
            planilha = load_workbook(io.BytesIO(conteudo), read_only=True, data_only=True).worksheets[0]
            return [list(linha) for linha in planilha.iter_rows(values_only=True)]
        except Exception:
            raise ErroImportacao("Não consegui abrir o arquivo Excel. Use o modelo da tela.")
    if nome.endswith(".csv"):
        try:
            texto = conteudo.decode("utf-8-sig")
        except UnicodeDecodeError:
            texto = conteudo.decode("latin-1")
        primeira = texto.split("\n", 1)[0]
        separador = ";" if primeira.count(";") >= primeira.count(",") else ","
        return [list(l) for l in csv.reader(io.StringIO(texto), delimiter=separador)]
    raise ErroImportacao("Envie um arquivo Excel (.xlsx) ou CSV (.csv).")


def ler_planilha(conteudo, nome):
    """Devolve [{linha, nome, cpf, telefone, data_nascimento}] (textos, como vieram).
    A primeira linha tem de ser o cabeçalho com pelo menos 'Nome' e 'CPF'."""
    if len(conteudo) > MAX_BYTES:
        raise ErroImportacao("Arquivo grande demais (máximo 2 MB).")
    linhas = _linhas_do_arquivo(conteudo, nome)
    if not linhas:
        raise ErroImportacao("O arquivo está vazio.")
    cabecalho = [normalizar(str(c or "")) for c in linhas[0]]
    colunas = {}
    for campo, apelidos in _NOMES_COLUNA.items():
        for i, c in enumerate(cabecalho):
            if c in apelidos:
                colunas[campo] = i
                break
    if "nome" not in colunas or "cpf" not in colunas:
        raise ErroImportacao("A primeira linha precisa ter as colunas 'Nome' e 'CPF' (e 'Telefone' e 'Data de nascimento').")

    def celula(linha, campo):
        i = colunas.get(campo)
        return _texto_da_celula(linha[i], campo) if i is not None and i < len(linha) else ""

    itens = []
    for n, linha in enumerate(linhas[1:], start=2):
        item = {"linha": n, **{c: celula(linha, c) for c in ("nome", "cpf", "telefone", "data_nascimento")}}
        if any(item[c] for c in ("nome", "cpf", "telefone", "data_nascimento")):
            itens.append(item)
    if not itens:
        raise ErroImportacao("Nenhuma linha preenchida abaixo do cabeçalho.")
    if len(itens) > MAX_LINHAS:
        raise ErroImportacao(f"Máximo de {MAX_LINHAS} linhas por importação (o arquivo tem {len(itens)}).")
    return itens


def modelo_xlsx():
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Pacientes"
    ws.append(["Nome", "CPF", "Telefone", "Data de nascimento"])
    ws.append(["Maria da Silva (exemplo - apague)", "529.982.247-25", "(27) 99999-1234", "05/03/1980"])
    for coluna, largura in zip("ABCD", (40, 18, 20, 20)):
        ws.column_dimensions[coluna].width = largura
    for linha in ws.iter_rows(min_row=2, max_col=4):
        for c in linha[1:]:
            c.number_format = "@"  # texto: o Excel não come o zero à esquerda
    saida = io.BytesIO()
    wb.save(saida)
    return saida.getvalue()


def so_digitos(valor):
    return re.sub(r"\D", "", valor or "")
