from django.db import migrations, models


class Migration(migrations.Migration):
    # Per 1 januari 2027 geven een aparte douche én bad samen 10 punten (was 7).

    dependencies = [
        ("puntenteller", "0008_remove_kengetal_buitenruimte_geen_buitenruimte_aftrek"),
    ]

    operations = [
        migrations.AlterField(
            model_name="kengetal",
            name="badkamer_baddouche_factor",
            field=models.DecimalField(decimal_places=2, default=10.0, max_digits=8),
        ),
    ]
