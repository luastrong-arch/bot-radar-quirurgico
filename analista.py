name: Bot Radar Quirurgico

on:
  schedule:
    # Ventanas aproximadas convertidas a UTC (CST = UTC-6)
    - cron: "30 13 * * *"   # 07:30 MX
    - cron: "0 17 * * *"    # 11:00 MX
    - cron: "30 21 * * *"   # 15:30 MX
    - cron: "0 0 * * *"     # 18:00 MX
    - cron: "0 5 * * *"     # 23:00 MX
    - cron: "0 7 * * *"     # 01:00 MX
  workflow_dispatch:

permissions:
  contents: write

jobs:
  ejecutar-bot:
    runs-on: ubuntu-latest
    steps:
      - name: Descargar repositorio
        uses: actions/checkout@v4

      - name: Configurar Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Instalar dependencias
        run: pip install -r requirements.txt

      - name: Ejecutar reloj, cerebro, quirurgico y analista
        run: |
          python reloj.py --forzar
          python analista.py

      - name: Guardar diario y archivos JSON actualizados
        run: |
          git config user.name "bot-automatizado"
          git config user.email "bot@users.noreply.github.com"
          git add -A
          git diff --staged --quiet || git commit -m "Actualizacion automatica del bot"
          git pull --rebase origin main
          git push
