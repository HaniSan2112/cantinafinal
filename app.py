from datetime import datetime
from functools import wraps
from uuid import uuid4

from flask import Flask, redirect, render_template, request, session

from banco import conectar, criar_tabelas


app = Flask(__name__)
app.secret_key = "sushi-digital-secret-2024"

criar_tabelas()


def garantir_coluna_mesa_pedidos():
    con = conectar()
    cur = con.cursor()
    colunas = [coluna[1] for coluna in cur.execute("PRAGMA table_info(pedidos)").fetchall()]
    alterou_tabela = False
    if "mesa" not in colunas:
        cur.execute("ALTER TABLE pedidos ADD COLUMN mesa INTEGER")
        alterou_tabela = True
    if "codigo_pedido" not in colunas:
        cur.execute("ALTER TABLE pedidos ADD COLUMN codigo_pedido TEXT")
        alterou_tabela = True
    if "status" not in colunas:
        cur.execute("ALTER TABLE pedidos ADD COLUMN status TEXT DEFAULT 'Pendente'")
        alterou_tabela = True
    if alterou_tabela:
        con.commit()
    con.close()


garantir_coluna_mesa_pedidos()

ADMIN_USUARIO = "admin"
ADMIN_SENHA = "sushi123"


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("admin_logado"):
            return redirect("/admin/login")
        return f(*args, **kwargs)

    return decorated


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    erro = None
    if request.method == "POST":
        usuario = request.form["usuario"]
        senha = request.form["senha"]
        if usuario == ADMIN_USUARIO and senha == ADMIN_SENHA:
            session["admin_logado"] = True
            return redirect("/produtos")
        erro = "Usuario ou senha incorretos."
    return render_template("admin_login.html", erro=erro)


@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect("/admin/login")


@app.route("/")
def index():
    con = conectar()
    cur = con.cursor()
    total_produtos = cur.execute("SELECT COUNT(*) FROM produtos").fetchone()[0]
    total_pedidos = cur.execute("SELECT COUNT(*) FROM pedidos").fetchone()[0]
    receita = cur.execute("SELECT SUM(total) FROM pedidos").fetchone()[0] or 0
    alertas = cur.execute("SELECT nome, estoque FROM produtos WHERE estoque < 5").fetchall()
    con.close()
    return render_template(
        "index.html",
        total_produtos=total_produtos,
        total_pedidos=total_pedidos,
        receita=receita,
        alertas=alertas,
    )


@app.route("/produtos")
def listar_produtos():
    con = conectar()
    cur = con.cursor()
    produtos = cur.execute("SELECT * FROM produtos ORDER BY nome").fetchall()
    con.close()
    return render_template("produtos.html", produtos=produtos)


@app.route("/pedidos")
def listar_pedidos():
    con = conectar()
    cur = con.cursor()
    pedidos = cur.execute(
        """
        SELECT
            COALESCE(p.codigo_pedido, CAST(p.id AS TEXT)) AS codigo,
            MIN(p.id) AS primeiro_id,
            p.mesa,
            GROUP_CONCAT(pr.nome || ' x' || p.quantidade, ', ') AS itens,
            SUM(p.quantidade) AS quantidade_total,
            SUM(p.total) AS total_pedido,
            p.data_pedido,
            COALESCE(MAX(p.status), 'Pendente') AS status
        FROM pedidos p
        JOIN produtos pr ON p.produto_id = pr.id
        GROUP BY COALESCE(p.codigo_pedido, CAST(p.id AS TEXT)), p.mesa, p.data_pedido
        ORDER BY primeiro_id DESC
        """
    ).fetchall()
    con.close()
    return render_template("pedidos.html", pedidos=pedidos)


@app.route("/ranking-vendas")
def ranking_vendas():
    con = conectar()
    cur = con.cursor()
    ranking = cur.execute(
        """
        SELECT
            pr.nome,
            SUM(p.quantidade) AS quantidade_vendida,
            SUM(p.total) AS faturamento,
            COUNT(p.id) AS total_pedidos
        FROM pedidos p
        JOIN produtos pr ON p.produto_id = pr.id
        GROUP BY pr.id, pr.nome
        ORDER BY quantidade_vendida DESC, faturamento DESC
        """
    ).fetchall()
    total_itens = cur.execute("SELECT SUM(quantidade) FROM pedidos").fetchone()[0] or 0
    total_receita = cur.execute("SELECT SUM(total) FROM pedidos").fetchone()[0] or 0
    produtos_vendidos = len(ranking)
    con.close()
    return render_template(
        "ranking_vendas.html",
        ranking=ranking,
        total_itens=total_itens,
        total_receita=total_receita,
        produtos_vendidos=produtos_vendidos,
    )


@app.route("/novo-pedido", methods=["GET", "POST"])
def novo_pedido():
    con = conectar()
    cur = con.cursor()

    if request.method == "POST":
        try:
            mesa = int(request.form["mesa"])
            produto_ids = [int(produto_id) for produto_id in request.form.getlist("produto_id") if produto_id]
            quantidades = [int(quantidade) for quantidade in request.form.getlist("quantidade") if quantidade]
        except ValueError:
            produtos = cur.execute(
                "SELECT id, nome, estoque FROM produtos WHERE estoque > 0"
            ).fetchall()
            con.close()
            return render_template(
                "novo_pedido.html",
                erro="Informe mesa, produto e quantidade validos.",
                produtos=produtos,
                mesa=request.form.get("mesa", ""),
            )

        if mesa <= 0 or not produto_ids or len(produto_ids) != len(quantidades) or any(qtd <= 0 for qtd in quantidades):
            produtos = cur.execute(
                "SELECT id, nome, estoque FROM produtos WHERE estoque > 0"
            ).fetchall()
            con.close()
            return render_template(
                "novo_pedido.html",
                erro="Informe a mesa e pelo menos um item com quantidade maior que zero.",
                produtos=produtos,
                mesa=mesa,
            )

        itens_por_produto = {}
        for produto_id, quantidade in zip(produto_ids, quantidades):
            itens_por_produto[produto_id] = itens_por_produto.get(produto_id, 0) + quantidade

        produtos_pedido = []
        for produto_id, quantidade_total in itens_por_produto.items():
            produto = cur.execute(
                "SELECT nome, preco, estoque FROM produtos WHERE id = ?", (produto_id,)
            ).fetchone()
            if not produto:
                con.close()
                return "Produto nao encontrado", 404

            nome_prod, preco, estoque_atual = produto
            if quantidade_total > estoque_atual:
                produtos = cur.execute(
                    "SELECT id, nome, estoque FROM produtos WHERE estoque > 0"
                ).fetchall()
                con.close()
                return render_template(
                    "novo_pedido.html",
                    erro=f"Estoque insuficiente para {nome_prod}! Disponivel: {estoque_atual} unidades.",
                    produtos=produtos,
                    mesa=mesa,
                )

            produtos_pedido.append((produto_id, quantidade_total, preco))

        data_pedido = datetime.now().strftime("%d/%m/%Y %H:%M")
        codigo_pedido = datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid4().hex[:6]
        for produto_id, quantidade, preco in produtos_pedido:
            cur.execute(
                """
                INSERT INTO pedidos (mesa, produto_id, quantidade, total, data_pedido, codigo_pedido, status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (mesa, produto_id, quantidade, preco * quantidade, data_pedido, codigo_pedido, "Pendente"),
            )
            cur.execute(
                "UPDATE produtos SET estoque = estoque - ? WHERE id = ?",
                (quantidade, produto_id),
            )

        con.commit()
        con.close()
        return redirect("/pedidos")

    produtos = cur.execute("SELECT id, nome, estoque FROM produtos WHERE estoque > 0").fetchall()
    con.close()
    return render_template("novo_pedido.html", produtos=produtos, erro=None, mesa="")


@app.route("/editar-pedido/<int:id>", methods=["GET", "POST"])
def editar_pedido(id):
    con = conectar()
    cur = con.cursor()

    pedido = cur.execute(
        "SELECT id, mesa, produto_id, quantidade FROM pedidos WHERE id = ?", (id,)
    ).fetchone()
    if not pedido:
        con.close()
        return "Pedido nao encontrado", 404

    if request.method == "POST":
        try:
            mesa = int(request.form["mesa"])
            produto_id = int(request.form["produto_id"])
            quantidade = int(request.form["quantidade"])
        except ValueError:
            produtos = cur.execute(
                "SELECT id, nome, estoque FROM produtos ORDER BY nome"
            ).fetchall()
            con.close()
            return render_template(
                "editar_pedido.html",
                pedido=pedido,
                produtos=produtos,
                erro="Informe mesa, produto e quantidade validos.",
            )

        if mesa <= 0 or quantidade <= 0:
            produtos = cur.execute(
                "SELECT id, nome, estoque FROM produtos ORDER BY nome"
            ).fetchall()
            con.close()
            return render_template(
                "editar_pedido.html",
                pedido=(id, mesa, produto_id, quantidade),
                produtos=produtos,
                erro="Mesa e quantidade devem ser maiores que zero.",
            )

        produto = cur.execute(
            "SELECT preco, estoque FROM produtos WHERE id = ?", (produto_id,)
        ).fetchone()
        if not produto:
            con.close()
            return "Produto nao encontrado", 404

        _pedido_id, _mesa_antiga, produto_antigo_id, quantidade_antiga = pedido
        preco, estoque_atual = produto
        estoque_disponivel = estoque_atual
        if produto_id == produto_antigo_id:
            estoque_disponivel += quantidade_antiga

        if quantidade > estoque_disponivel:
            produtos = cur.execute(
                "SELECT id, nome, estoque FROM produtos ORDER BY nome"
            ).fetchall()
            con.close()
            return render_template(
                "editar_pedido.html",
                pedido=(id, mesa, produto_id, quantidade),
                produtos=produtos,
                erro=f"Estoque insuficiente! Disponivel: {estoque_disponivel} unidades.",
            )

        if produto_id == produto_antigo_id:
            diferenca = quantidade - quantidade_antiga
            cur.execute(
                "UPDATE produtos SET estoque = estoque - ? WHERE id = ?",
                (diferenca, produto_id),
            )
        else:
            cur.execute(
                "UPDATE produtos SET estoque = estoque + ? WHERE id = ?",
                (quantidade_antiga, produto_antigo_id),
            )
            cur.execute(
                "UPDATE produtos SET estoque = estoque - ? WHERE id = ?",
                (quantidade, produto_id),
            )

        cur.execute(
            """
            UPDATE pedidos
            SET mesa = ?, produto_id = ?, quantidade = ?, total = ?
            WHERE id = ?
            """,
            (mesa, produto_id, quantidade, preco * quantidade, id),
        )
        con.commit()
        con.close()
        return redirect("/pedidos")

    produtos = cur.execute("SELECT id, nome, estoque FROM produtos ORDER BY nome").fetchall()
    con.close()
    return render_template("editar_pedido.html", pedido=pedido, produtos=produtos, erro=None)


@app.route("/deletar-pedido/<int:id>", methods=["POST"])
def deletar_pedido(id):
    con = conectar()
    cur = con.cursor()
    pedido = cur.execute(
        "SELECT produto_id, quantidade FROM pedidos WHERE id = ?", (id,)
    ).fetchone()
    if not pedido:
        con.close()
        return "Pedido nao encontrado", 404

    produto_id, quantidade = pedido
    cur.execute(
        "UPDATE produtos SET estoque = estoque + ? WHERE id = ?",
        (quantidade, produto_id),
    )
    cur.execute("DELETE FROM pedidos WHERE id = ?", (id,))
    con.commit()
    con.close()
    return redirect("/pedidos")


@app.route("/deletar-pedido-grupo/<codigo>", methods=["POST"])
def deletar_pedido_grupo(codigo):
    con = conectar()
    cur = con.cursor()
    itens = cur.execute(
        """
        SELECT id, produto_id, quantidade
        FROM pedidos
        WHERE COALESCE(codigo_pedido, CAST(id AS TEXT)) = ?
        """,
        (codigo,),
    ).fetchall()
    if not itens:
        con.close()
        return "Pedido nao encontrado", 404

    for _id, produto_id, quantidade in itens:
        cur.execute(
            "UPDATE produtos SET estoque = estoque + ? WHERE id = ?",
            (quantidade, produto_id),
        )
    cur.execute(
        "DELETE FROM pedidos WHERE COALESCE(codigo_pedido, CAST(id AS TEXT)) = ?",
        (codigo,),
    )
    con.commit()
    con.close()
    return redirect("/pedidos")


@app.route("/atualizar-status-pedido/<codigo>", methods=["POST"])
def atualizar_status_pedido(codigo):
    status = request.form.get("status", "Pendente")
    status_validos = {"Pendente", "Preparando", "Pronto", "Entregue", "Cancelado"}
    if status not in status_validos:
        status = "Pendente"

    con = conectar()
    cur = con.cursor()
    cur.execute(
        """
        UPDATE pedidos
        SET status = ?
        WHERE COALESCE(codigo_pedido, CAST(id AS TEXT)) = ?
        """,
        (status, codigo),
    )
    con.commit()
    con.close()
    return redirect("/pedidos")


@app.route("/imprimir-pedido/<codigo>")
def imprimir_pedido(codigo):
    con = conectar()
    cur = con.cursor()
    itens = cur.execute(
        """
        SELECT
            COALESCE(p.codigo_pedido, CAST(p.id AS TEXT)) AS codigo,
            p.mesa,
            pr.nome,
            p.quantidade,
            p.total,
            p.data_pedido,
            COALESCE(p.status, 'Pendente') AS status
        FROM pedidos p
        JOIN produtos pr ON p.produto_id = pr.id
        WHERE COALESCE(p.codigo_pedido, CAST(p.id AS TEXT)) = ?
        ORDER BY p.id
        """,
        (codigo,),
    ).fetchall()
    con.close()

    if not itens:
        return "Pedido nao encontrado", 404

    total_pedido = sum(item[4] for item in itens)
    quantidade_total = sum(item[3] for item in itens)
    return render_template(
        "imprimir_pedido.html",
        codigo=codigo,
        itens=itens,
        mesa=itens[0][1],
        data_pedido=itens[0][5],
        status=itens[0][6],
        total_pedido=total_pedido,
        quantidade_total=quantidade_total,
    )


@app.route("/cadastrar-produto", methods=["GET", "POST"])
@login_required
def cadastrar_produto():
    if request.method == "POST":
        nome = request.form["nome"]
        preco = float(request.form["preco"])
        estoque = int(request.form["estoque"])
        descricao = request.form.get("descricao", "")
        con = conectar()
        cur = con.cursor()
        cur.execute(
            "INSERT INTO produtos (nome, preco, estoque, descricao) VALUES (?, ?, ?, ?)",
            (nome, preco, estoque, descricao),
        )
        con.commit()
        con.close()
        return redirect("/produtos")
    return render_template("cadastrar_produto.html")


@app.route("/editar-produto/<int:id>", methods=["GET", "POST"])
@login_required
def editar_produto(id):
    con = conectar()
    cur = con.cursor()
    if request.method == "POST":
        nome = request.form["nome"]
        preco = float(request.form["preco"])
        estoque = int(request.form["estoque"])
        descricao = request.form.get("descricao", "")
        cur.execute(
            "UPDATE produtos SET nome = ?, preco = ?, estoque = ?, descricao = ? WHERE id = ?",
            (nome, preco, estoque, descricao, id),
        )
        con.commit()
        con.close()
        return redirect("/produtos")
    produto = cur.execute(
        "SELECT id, nome, preco, estoque, descricao FROM produtos WHERE id = ?", (id,)
    ).fetchone()
    con.close()
    if not produto:
        return "Produto nao encontrado", 404
    return render_template("editar_produto.html", produto=produto)


@app.route("/deletar-produto/<int:id>", methods=["POST"])
@login_required
def deletar_produto(id):
    con = conectar()
    cur = con.cursor()
    cur.execute("DELETE FROM produtos WHERE id = ?", (id,))
    con.commit()
    con.close()
    return redirect("/produtos")


if __name__ == "__main__":
    app.run(debug=True)
