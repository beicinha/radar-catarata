import os
import unittest
from datetime import datetime
from unittest import mock

import alerta_licitacao as al

MUN = {"3505500": ["Barretos", -20.55, -48.57], "2503704": ["Cajazeiras", -6.89, -38.56]}


def lic(iid, objeto, quando="31/12/2026 13:00", cidade="Cajazeiras", uf="PB", ibge="2503704", externo=""):
    return {"id_licitacao": iid, "titulo": "Chamamento Público 2/2026", "municipio_IBGE": ibge, "uf": uf,
            "orgao": "MUNICIPIO DE " + cidade.upper(), "objeto": objeto, "aberturaComHora": quando,
            "link": f"https://alertalicitacao.com.br/!licitacao/{iid}", "linkExterno": externo,
            "municipio": cidade, "tipo": "Chamamento público", "valor": "1272750",
            "primeira_vez": "2026-12-23", "visto": "2026-12-23", "termos": ["catarata"]}


class Alerta(unittest.TestCase):
    def test_sem_chave_pula_sem_status(self):
        with mock.patch.object(al, "chave", return_value=""):
            self.assertEqual(al.coletar({}, "2026-12-23", datetime.now(al.BRT), MUN, lambda i: 1, [], {}, []),
                             ([], []))

    def test_id_pncp(self):
        self.assertEqual(al.id_pncp("PNCP-08923971000115-1-000001-2026"), "pncp:08923971000115/2026/1")
        self.assertIsNone(al.id_pncp("DM-N-CBD39C0C"))

    def test_manutencao(self):
        self.assertTrue(al.em_manutencao(datetime(2026, 12, 23, 3, 0, tzinfo=al.BRT)))
        self.assertFalse(al.em_manutencao(datetime(2026, 12, 23, 3, 30, tzinfo=al.BRT)))

    def test_monta_itens_mantem_link_do_alerta_e_tira_duplicados(self):
        cache = {"licitacoes": {
            "DM-N-1": lic("DM-N-1", "Credenciamento de empresa para cirurgias de catarata e pterígio",
                          externo="http://www.diariomunicipal.com.br/famup/materia/1"),
            "PNCP-08923971000115-1-000001-2026": lic("PNCP-08923971000115-1-000001-2026",
                                                     "Credenciamento para cirurgias de catarata"),
            "DM-N-2": lic("DM-N-2", "Aquisição de óculos e colírios"),
            "DM-N-3": lic("DM-N-3", "Credenciamento para cirurgias de catarata", quando="01/12/2026 09:00"),
        }}
        itens = al.montar(cache, "2026-12-23", MUN, lambda i: 1234, {"pncp:08923971000115/2026/1"}, set(), set())
        self.assertEqual([i["id"] for i in itens], ["alerta:DM-N-1"])
        it = itens[0]
        self.assertEqual(it["fonte"], "Plataforma privada")
        self.assertEqual(it["plataforma_nome"], "Alerta Licitação")
        self.assertEqual(it["link"], "http://www.diariomunicipal.com.br/famup/materia/1")
        self.assertEqual(it["link_alerta"], "https://alertalicitacao.com.br/!licitacao/DM-N-1")
        self.assertEqual(it["encerramento"], "2026-12-31T13:00")
        self.assertEqual(it["categoria"], "Catarata")
        self.assertEqual(it["dist_km"], 1234)

    def test_teto_diario_impede_consulta_nova(self):
        agora = datetime(2026, 12, 23, 14, 0, tzinfo=al.BRT)
        cache = {"uso": {"dia": "2026-12-23", "consultas": ["x"] * al.TETO_CONSULTAS_DIA, "licitacoes": 0}}
        with mock.patch.object(al, "_get") as get:
            with self.assertRaises(RuntimeError):
                al.consultar(cache, "chave", agora)
            get.assert_not_called()

    def test_chave_vai_no_cabecalho_e_nao_na_url(self):
        resposta = mock.Mock(returncode=0, stdout='{"totalErros":0,"paginas":1,"licitacoes":[]}')
        with mock.patch.object(al.subprocess, "run", return_value=resposta) as run:
            al._get({"palavra_chave": "catarata"}, "SEGREDO123")
        args, kw = run.call_args
        self.assertNotIn("SEGREDO123", " ".join(args[0]))
        self.assertIn("SEGREDO123", kw["input"])


if __name__ == "__main__":
    unittest.main()
