# Adega Business Intelligence

Sistema de engenharia financeira e controle de lucro para adegas e pequenos
comércios, em Python/Flask com SQLite. Painel único com login de administrador:
faturamento, sócios, custo real da folha (salário base x 1,4), custos fixos,
teto operacional de 65%, reserva de 10%, rendimento de 25% e alerta quando a
folha passa de 20% do faturamento. Os dados salvam automaticamente enquanto
digita.

## Como rodar localmente

1. Crie e ative o ambiente virtual:

   ```bash
   python3 -m venv venv
   source venv/bin/activate
   ```

2. Instale as dependências:

   ```bash
   pip install -r requirements.txt
   ```

3. Inicie o servidor:

   ```bash
   python app.py
   ```

   Acesse em `http://localhost:5000`. No primeiro acesso, o sistema pede a
   criação do usuário administrador, da senha (mínimo de 8 caracteres) e do
   PIN de recuperação de 6 dígitos.

## Chave de sessão (SECRET_KEY)

Não existe chave escrita no código. O sistema usa, nesta ordem:

1. A variável de ambiente `SECRET_KEY`, se estiver definida.
2. Um arquivo local `.secret_key` ao lado do `app.py`, gerado uma única vez
   com chave forte e permissão restrita (0600). Ele fica fora do Git.

Se o arquivo for apagado, só as sessões abertas caem; as senhas continuam as
mesmas. Para definir a chave pelo ambiente, use um valor longo e aleatório
guardado no seu cofre de senhas, nunca no código.

Outras variáveis opcionais: `DATABASE_URL` (troca o banco; o padrão é o
SQLite `adega.db`), `SESSION_COOKIE_SECURE=1` (força cookie Secure mesmo fora
de HTTPS), `FLASK_DEBUG=1` (só para desenvolvimento local), `HOST` e `PORT`.

## Segurança

- Senha e PIN guardados com hash; senha mínima de 8 caracteres.
- Bloqueio temporário de 15 minutos após 5 tentativas erradas de login ou PIN.
- Proteção CSRF nos formulários e nas APIs.
- Cookies de sessão HttpOnly, SameSite=Lax e Secure quando acessado por HTTPS.
- Valores salvos validados no servidor (número, sem negativo, com teto).
- Banco antigo sem a coluna do PIN é migrado na subida, sem apagar dados;
  o usuário cadastra o PIN no painel depois de entrar com a senha.

## Visual

Ferramenta de trabalho com um único CSS padrão (`static/css/tema.css`) para
as três telas (login, redefinir senha e painel): paleta plana e sóbria,
contraste conferido, campo claro sempre com letra escura e layout de celular
em uma coluna, com teclado numérico nos campos de dinheiro e tabela de
encargos com rolagem própria.

## Testes

Ciclo completo com banco fictício descartável (não toca em produção):

```bash
python tests/test_app.py
```

## Deploy no PythonAnywhere

1. Suba os arquivos para o GitHub.
2. No PythonAnywhere, abra um console Bash e clone o repositório.
3. Na aba **Web**, crie o web app com **Manual Configuration** e Python
   recente, apontando Source Code e Working Directory para a pasta clonada.
4. No arquivo WSGI, ajuste o caminho e importe o app:

   ```python
   import sys

   path = '/home/SEU_USUARIO/Engenharia-Financeira---Adega'
   if path not in sys.path:
       sys.path.append(path)

   from app import app as application
   ```

5. No console, instale as dependências: `pip install -r requirements.txt`
   (no virtualenv do web app, se usar um).
6. Ative **Force HTTPS** na aba Web e clique em **Reload**.

Antes de publicar por cima de uma versão no ar: faça backup do código e do
banco `adega.db` do servidor, compare a cópia do servidor com o repositório
e só então suba os arquivos novos.

## Tecnologias

- Backend: Python / Flask, Flask-SQLAlchemy, Flask-Login, SQLite
- Frontend: HTML, um CSS padrão único, JavaScript puro
