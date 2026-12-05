from django.db import migrations


class Migration(migrations.Migration):
    # Per 1 januari 2027 geeft het ontbreken van buitenruimte 0 punten in plaats
    # van 5 punten aftrek.

    dependencies = [
        ("puntenteller", "0007_gebruikersinvoer_author_created_updated"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="kengetal",
            name="buitenruimte_geen_buitenruimte_aftrek",
        ),
    ]
