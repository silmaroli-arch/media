"""Página de apresentação (media.med.br sem login): título com a dor, seções de
importação e Malu, e vídeo só quando o arquivo existe (2026-12-23)."""
import os

from app import create_app

app = create_app()
app.config["WTF_CSRF_ENABLED"] = False


def checar(nome, condicao):
    print(f"[{'OK' if condicao else 'FALHOU'}] {nome}")
    assert condicao, nome


video = os.path.join(app.static_folder, "video", "anuncio.mp4")
assert not os.path.exists(video), "o teste espera não existir o vídeo"
c = app.test_client()
r = c.get("/")
html = r.get_data(as_text=True)
checar("Página abre sem login", r.status_code == 200)
checar("Título abre com a dor", "Exame cancelado por preparo mal feito" in html)
checar("Seção de importação em massa", "Menos digitação no dia a dia" in html and "importar-pacientes-conferir.png" in html)
checar("Seção da Malu", "Conheça a Malu" in html)
checar("Sem vídeo quando o arquivo não existe", "<video" not in html)
for img in ("importar-pacientes-conferir.png", "importar-agenda-conferir.png", "importar-pdf-preparo-modal.png"):
    checar(f"Imagem existe: {img}", os.path.exists(os.path.join(app.static_folder, "img", "site", img)))
os.makedirs(os.path.dirname(video), exist_ok=True)
try:
    open(video, "wb").write(b"x")
    html = c.get("/").get_data(as_text=True)
    checar("Vídeo aparece quando o arquivo existe", "<video" in html and "video/anuncio.mp4" in html)
finally:
    os.remove(video)
    os.rmdir(os.path.dirname(video))
print("TUDO OK")
