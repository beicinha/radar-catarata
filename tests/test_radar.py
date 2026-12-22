import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import timedelta

import analise_editais
import avisar
import coletor
import consorcios
import regras


class Filtros(unittest.TestCase):
    def test_compras_e_turismo_nao_sao_cirurgia(self):
        for objeto in (
            'CONTRATAÇÃO PARA O FORNECIMENTO PARCELADO DE CAIXAS CIRÚRGICAS PARA PROCEDIMENTOS DE CIRURGIA DE CATARATA',
            'Kit de vitrectomia e para facoemulsificação, lentes intraoculares',
        ):
            self.assertEqual(regras.classificar(objeto), 'Material/compra')
            self.assertFalse(avisar.relevante({'categoria': 'Catarata', 'objeto': objeto}))
        self.assertIsNone(regras.classificar('Passeio turístico às Cataratas do Iguaçu'))

    def test_servico_com_insumos_continua_relevante(self):
        objeto = 'Credenciamento para prestação de serviços de cirurgia de catarata com fornecimento de lentes, insumos e equipamentos'
        self.assertEqual(regras.classificar(objeto), 'Catarata')
        self.assertTrue(avisar.relevante({'categoria': 'Catarata', 'objeto': objeto}))

    def test_credenciamento_com_prestadores_deve_ser_conferido(self):
        self.assertTrue(avisar.relevante({'objeto': 'Credenciamento de cirurgia de catarata', 'vencedores': ['Prestador']}))
        self.assertFalse(avisar.relevante({'objeto': 'Contratação para realização de cirurgias de catarata', 'vencedores': ['Prestador']}))

    def test_diario_administrativo_e_resultados(self):
        for objeto in ('SEMSA Arquivos diversos 2019. Auditoria catarata CX 509 2018. Processo de licitação.',
                       'Extrato de contrato de cirurgia de catarata, termo aditivo'):
            self.assertFalse(regras.diario_contratacao(objeto))
        self.assertTrue(regras.diario_contratacao('Aviso de licitação para prestação de serviços de cirurgia de catarata'))

    def test_preco_de_material_nao_e_valor_cirurgico(self):
        for desc in ('Kit para cirurgia de catarata', 'Blefarostato para cirurgia de catarata', 'Passeio turístico às Cataratas'):
            self.assertFalse(regras.valor_cirurgia({'descricao': desc}))
        self.assertTrue(regras.valor_cirurgia({'descricao': 'Facoemulsificação com implante de LIO e insumos inclusos'}))

    def test_consultas_multiespecialidades_e_locacao_nao_disparam(self):
        for objeto in ('Credenciamento de consultas em cirurgia geral, cirurgia vascular e oftalmologia',
                       'Locação de microscópio cirúrgico oftalmológico com manutenção integral'):
            self.assertFalse(avisar.relevante({'objeto': objeto}))

    def test_catarata_so_nos_itens_do_edital(self):
        base = {'categoria': 'Oftalmologia', 'encerramento': '2099-12-29T08:59',
                'objeto': 'Contratação de empresa especializada na realização de procedimentos oftalmológicos'}
        self.assertFalse(avisar.relevante(base))
        item = dict(base, faco={'valor': 2375.04, 'qtd': 3000.0, 'desc': 'LOTE ÚNICO - CIRURGIA DE CATARATA I'})
        self.assertTrue(avisar.relevante(item))
        material = dict(base, faco={'valor': 3.37, 'qtd': 68400.0,
                                    'desc': 'Material Especial Oftalmologia p/ uso em facoemulsificador'})
        self.assertFalse(avisar.relevante(material))

    def test_prazo_hora_encerrada(self):
        item = {'objeto': 'Credenciamento de cirurgia de catarata',
                'encerramento': (avisar.AGORA - timedelta(minutes=1)).isoformat()}
        self.assertFalse(avisar.relevante(item))

    def test_negacoes_e_equipamento_do_municipio(self):
        for texto in ('A vistoria não será obrigatória.', 'Não será exigido atestado de capacidade técnica.',
                      'O município disponibilizará equipamentos, incluindo facoemulsificador e microscópio cirúrgico.'):
            self.assertEqual(analise_editais.analisar_texto(texto)['exige'], [])
        self.assertTrue(analise_editais.analisar_texto('Será exigido atestado de capacidade técnica.')['exige'])

    def test_fonte_inacessivel_nao_vira_zero_resultados(self):
        with patch.object(coletor, 'load', side_effect=lambda f, d: [{'nome': 'Fonte', 'url': 'https://example.org'}] if f == 'fontes_oss.json' else {}), \
                patch.object(coletor, 'curl', side_effect=RuntimeError('indisponível')):
            itens, status = coletor.coletar_oss({})
        self.assertFalse(status[0]['ok'])


class Avisos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name)
        self.item = {'id': 'teste', 'objeto': 'Credenciamento de cirurgia de catarata',
                     'categoria': 'Catarata', 'primeira_vez': '2020-01-01'}
        self.escrever([self.item])
        self.patches = [patch.object(avisar, 'AQUI', self.tmp.name),
                        patch.object(avisar.sys, 'argv', ['avisar.py'])]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def escrever(self, itens):
        (self.p / 'dados.json').write_text(json.dumps({'itens': itens}))

    def rodar(self):
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                avisar.main()
            except SystemExit as erro:
                if erro.code != 1:
                    raise

    def test_recupera_whatsapp_sem_repetir_email(self):
        with patch.object(avisar, 'enviar_email', return_value=True) as email, \
                patch.object(avisar, 'enviar_whatsapp', side_effect=['falha_conexao', 'aceito_sem_confirmacao']) as zap:
            self.rodar()
            self.rodar()
            self.assertEqual(email.call_count, 1)
            self.assertEqual(zap.call_count, 2)

    def test_excecao_email_nao_impede_whatsapp(self):
        with patch.object(avisar, 'enviar_email', side_effect=RuntimeError('SMTP')), \
                patch.object(avisar, 'enviar_whatsapp', return_value='aceito_sem_confirmacao') as zap:
            self.rodar()
            zap.assert_called_once()

    def test_aceito_nao_significa_entregue_nem_repete_na_mesma_rodada(self):
        with patch.object(avisar, 'enviar_email', return_value=True), \
                patch.object(avisar, 'enviar_whatsapp', return_value='aceito_sem_confirmacao') as zap:
            self.rodar()
            self.rodar()
            self.assertEqual(zap.call_count, 1)
        estado = json.loads((self.p/'avisados.json').read_text())['teste']['whatsapp']
        self.assertEqual(estado['status'], 'aceito_sem_confirmacao')

    def test_legado_preserva_email_e_recupera_whatsapp(self):
        (self.p/'avisados.json').write_text(json.dumps({'teste': '2026-11-07'}))
        with patch.object(avisar, 'enviar_email') as email, \
                patch.object(avisar, 'enviar_whatsapp', return_value='aceito_sem_confirmacao') as zap:
            self.rodar()
            email.assert_not_called()
            zap.assert_called_once()

    def test_simulacao_nao_envia_nem_grava(self):
        with patch.object(avisar.sys, 'argv', ['avisar.py', '--teste']), \
                patch.object(avisar, 'enviar_email') as email, patch.object(avisar, 'enviar_whatsapp') as zap:
            self.rodar()
            email.assert_not_called()
            zap.assert_not_called()
        self.assertFalse((self.p/'avisados.json').exists())
        self.assertFalse((self.p/'status_avisos.json').exists())

    def test_historico_corrompido_nao_reenvia_tudo(self):
        (self.p/'avisados.json').write_text('inválido')
        with self.assertRaises(ValueError), patch.object(avisar, 'enviar_email') as email:
            self.rodar()
        email.assert_not_called()

    def test_lote_so_marca_itens_realmente_incluidos(self):
        self.escrever([dict(self.item, id=str(n)) for n in range(20)])
        with patch.object(avisar, 'enviar_email', return_value=True), \
                patch.object(avisar, 'enviar_whatsapp', return_value='aceito_sem_confirmacao'):
            self.rodar()
        h = json.loads((self.p/'avisados.json').read_text())
        self.assertEqual(sum('email' in i for i in h.values()), 15)
        self.assertEqual(sum('whatsapp' in i for i in h.values()), 5)

    def test_teste_whatsapp_simulado_nao_envia(self):
        with patch.object(avisar.sys, 'argv', ['avisar.py', '--teste-whatsapp', '--teste']), \
                patch.object(avisar, 'enviar_whatsapp') as zap:
            self.rodar()
            zap.assert_not_called()
        self.assertFalse((self.p/'avisados.json').exists())

    def test_whatsapp_aceito_nao_repete_nos_dias_seguintes(self):
        h = {'whatsapp': {'status': 'aceito_sem_confirmacao', 'aceitas': 1,
                          'ultima_tentativa': (avisar.AGORA - timedelta(days=3)).isoformat()}}
        self.assertFalse(avisar.pendente(h, 'whatsapp'))

    def test_monitoramento_horario_so_avisa_oportunidade_nova(self):
        (self.p/'inicio_monitoramento.json').write_text(json.dumps({'ids_existentes': ['teste']}))
        with patch.object(avisar, 'enviar_email', return_value=True) as email, \
                patch.object(avisar, 'enviar_whatsapp', return_value='aceito_sem_confirmacao') as zap:
            self.rodar()
            email.assert_not_called()
            zap.assert_not_called()
            self.escrever([self.item, dict(self.item, id='novo')])
            self.rodar()
            self.rodar()
            email.assert_called_once()
            zap.assert_called_once()
            self.assertEqual([i['id'] for i in email.call_args.args[0]], ['novo'])

    def test_falha_em_item_novo_continua_pendente(self):
        (self.p/'inicio_monitoramento.json').write_text(json.dumps({'ids_existentes': ['antigo']}))
        with patch.object(avisar, 'enviar_email', side_effect=[False, True]) as email, \
                patch.object(avisar, 'enviar_whatsapp', side_effect=['falha_conexao', 'aceito_sem_confirmacao']) as zap:
            self.rodar()
            self.rodar()
            self.rodar()
            self.assertEqual(email.call_count, 2)
            self.assertEqual(zap.call_count, 2)

    def test_resposta_callmebot_negativa_nao_e_sucesso(self):
        for resposta in ('Message not sent', 'Error: invalid API key', 'Your message was not sent, queued requests failed'):
            self.assertNotEqual(avisar.interpretar_whatsapp(resposta), 'aceito_sem_confirmacao')
        self.assertEqual(avisar.interpretar_whatsapp('Message queued. You will receive it soon.'), 'aceito_sem_confirmacao')
        self.assertEqual(avisar.interpretar_whatsapp('Message sent successfully'), 'aceito_sem_confirmacao')
        self.assertEqual(avisar.interpretar_whatsapp('Unexpected page'), 'resposta_desconhecida')
        pausada = ('Message to: +[x] Text to send: oi Your Account is Paused due to technical issues. '
                   'Please send the word " resume " to your bot to re-enable the service for your number.')
        self.assertEqual(avisar.interpretar_whatsapp(pausada), 'conta_pausada')
        self.assertTrue(avisar.pendente({'whatsapp': {'status': 'conta_pausada'}}, 'whatsapp'))



class EmailBrevo(unittest.TestCase):
    def test_sem_gmail_usa_brevo(self):
        env = {'BREVO_API_KEY': 'k', 'MAIL_FROM_EMAIL': 'a@b.c', 'EMAIL_TO': 'd@e.f'}
        with patch.dict('os.environ', env, clear=True), patch.object(avisar, 'enviar_brevo', return_value=True) as b:
            self.assertTrue(avisar.enviar_email([{}], 'texto'))
        self.assertTrue(b.call_args[0][0].startswith('[Radar Catarata]'))

    def test_sem_configuracao(self):
        with patch.dict('os.environ', {}, clear=True), contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(avisar.enviar_email([{}], 'texto'))

class Distancia(unittest.TestCase):
    def test_base_barretos_e_coordenada(self):
        i = {'municipio': 'Barretos', 'uf': 'SP', 'dist_km': 79}
        coletor.completar_coord(i)
        self.assertEqual(i['dist_km'], 0)
        self.assertEqual(len(i['coord']), 2)
        m = {'municipio': 'Monte Alto', 'uf': 'SP', 'dist_km': 0}
        coletor.completar_coord(m)
        self.assertTrue(70 <= m['dist_km'] <= 90)

    def test_distancia_antiga_sem_coordenada_e_descartada(self):
        dados = {'base': 'Monte Alto/SP', 'itens': [
            {'id': 'x', 'fonte': 'Site OSS/AME', 'municipio': '', 'uf': '', 'dist_km': 300,
             'objeto': 'chamamento oftalmologia catarata'}]}
        r = coletor.revisar_dados(dados)
        self.assertEqual(r['base'], 'Barretos/SP')
        self.assertIsNone(r['itens'][0]['dist_km'])

class Consorcio(unittest.TestCase):
    MUN = {"3505500": ["Barretos", 0, 0], "3509502": ["Colina", 0, 0], "3528007": ["Jaborandi", 0, 0],
           "3523206": ["Guaíra", 0, 0], "3550605": ["São Paulo", 0, 0], "3542602": ["Registro", 0, 0]}
    POP = {"3505500": 120000, "3509502": 18000, "3528007": 6000, "3523206": 40000}

    def test_lista_de_cidades_do_edital(self):
        texto = ("O consórcio é formado pelos municípios de Barretos, Colina, Jaborandi e Guaíra. "
                 + "x" * 300 + " Registro de preços em São Paulo.")
        self.assertEqual(consorcios.cidades_no_texto(texto, "SP", self.MUN),
                         ["3505500", "3509502", "3523206", "3528007"])

    def test_citacao_solta_nao_vira_lista(self):
        texto = "Sede em Barretos. " + "y" * 200 + " Atendimento em Colina."
        self.assertEqual(consorcios.cidades_no_texto(texto, "SP", self.MUN), [])

    def test_populacao_do_consorcio_soma_as_cidades(self):
        item = {"id": "pncp:12345678000199/2026/1", "orgao": "CONSORCIO INTERMUNICIPAL DE SAUDE", "habitantes": 120000}
        cache = {"12345678000199": {"municipios": ["3509502", "3528007", "3523206"], "fonte": "edital"}}
        u = consorcios.publico(item, self.MUN, self.POP, "3505500", cache, {})
        self.assertEqual((u["tipo"], u["cidades"], u["pop"]), ("consorcio", 4, 184000))

    def test_consorcio_sem_lista_nao_usa_habitantes_da_sede(self):
        item = {"id": "pncp:12345678000199/2026/1", "orgao": "CONSORCIO INTERMUNICIPAL DE SAUDE", "habitantes": 120000}
        u = consorcios.publico(item, self.MUN, self.POP, "3505500", {}, {})
        self.assertIsNone(u["pop"])

    def test_potencial_com_quantidade_do_edital(self):
        p = consorcios.potencial({"categoria": "Catarata", "faco": {"qtd": 10000, "valor": 964.5}})
        self.assertEqual((p["pacientes"], p["total"], p["base"]), (10000, 9645000, "edital"))

    def test_potencial_estimado_pela_populacao_com_valor_sus(self):
        p = consorcios.potencial({"categoria": "Catarata", "publico": {"tipo": "municipio", "pop": 100000}})
        self.assertEqual((p["pacientes"], p["valor_base"], p["base"]), (300, "SUS", "estimativa"))
        self.assertEqual(p["total"], round(300 * 771.60))

    def test_preco_baixo_demais_nao_e_catarata(self):
        p = consorcios.potencial({"categoria": "Oftalmologia", "objeto": "consultas",
                                  "faco": {"qtd": 9000, "valor": 90.12}})
        self.assertIsNone(p)

    def test_consulta_sem_cirurgia_nao_tem_potencial(self):
        self.assertIsNone(consorcios.potencial({"categoria": "Oftalmologia", "objeto": "consultas oftalmológicas",
                                                "publico": {"pop": 50000}}))


class LimiteDeTempo(unittest.TestCase):
    """Diários das associações: com limite de tempo estourado, devolve parcial em vez de travar."""

    def test_limite_estourado_para_sem_erro(self):
        import diarios_municipais
        chamadas = []
        def curl_falso(url, timeout=40, tries=2):
            chamadas.append(url)
            return "busca_avancada"
        op, mapa, st = diarios_municipais.coletar(curl_falso, {}, "2026-12-22", {}, lambda *a: None,
                                                  lambda ib: None, {}, pausa=0, orcamento_s=-1)
        self.assertEqual((op, mapa, chamadas), ([], [], []))
        self.assertTrue(st["parcial"])
        self.assertNotIn("sem_resposta", st)

    def test_sem_limite_procura_normalmente(self):
        import diarios_municipais
        chamadas = []
        def curl_falso(url, timeout=40, tries=2):
            chamadas.append(url)
            return "busca_avancada"
        _, _, st = diarios_municipais.coletar(curl_falso, {}, "2026-12-22", {}, lambda *a: None,
                                              lambda ib: None, {}, pausa=0)
        self.assertEqual(len(chamadas), len(diarios_municipais.ASSOCIACOES) * len(diarios_municipais.TERMOS))
        self.assertNotIn("parcial", st)

    def test_cnes_sem_resposta_nao_repete_a_mesma_cidade(self):
        import estrutura_municipal
        chamadas = []
        itens = [{"municipio": "Barretos", "uf": "SP", "categoria": "Catarata"},
                 {"municipio": "Barretos", "uf": "SP", "categoria": "Oftalmologia"}]
        with patch.object(estrutura_municipal, "carregar", return_value={}), \
             patch.object(estrutura_municipal, "salvar"), \
             patch.object(estrutura_municipal, "_consulta", side_effect=lambda ib: chamadas.append(ib)), \
             contextlib.redirect_stdout(io.StringIO()):
            coletor.aplicar_estrutura(itens)
        self.assertEqual(len(chamadas), 1)

    def test_cnes_com_limite_estourado_usa_so_o_guardado(self):
        import estrutura_municipal
        chamadas = []
        itens = [{"municipio": "Barretos", "uf": "SP", "categoria": "Catarata"}]
        with patch.dict("os.environ", {"ESTR_ORCAMENTO_S": "-1"}), \
             patch.object(estrutura_municipal, "carregar", return_value={}), \
             patch.object(estrutura_municipal, "salvar"), \
             patch.object(estrutura_municipal, "_consulta", side_effect=lambda ib: chamadas.append(ib)), \
             contextlib.redirect_stdout(io.StringIO()) as saida:
            coletor.aplicar_estrutura(itens)
        self.assertEqual(chamadas, [])
        self.assertIn("limite de tempo", saida.getvalue())

    def test_cnes_fora_do_ar_para_depois_de_8_falhas(self):
        import estrutura_municipal
        chamadas = []
        cidades = ["Barretos", "Bebedouro", "Olímpia", "Colina", "Jaborandi", "Guaíra", "Terra Roxa",
                   "Viradouro", "Monte Azul Paulista", "Pitangueiras", "Severínia", "Cajobi"]
        itens = [{"municipio": c, "uf": "SP", "categoria": "Catarata"} for c in cidades]
        with patch.object(estrutura_municipal, "carregar", return_value={}), \
             patch.object(estrutura_municipal, "salvar"), \
             patch.object(estrutura_municipal, "_consulta", side_effect=lambda ib: chamadas.append(ib)), \
             contextlib.redirect_stdout(io.StringIO()):
            coletor.aplicar_estrutura(itens)
        self.assertEqual(len(chamadas), 8)


if __name__ == '__main__':
    unittest.main()
