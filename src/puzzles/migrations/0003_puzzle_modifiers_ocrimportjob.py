"""Add Puzzle.modifiers_json and OCRImportJob model."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("puzzles", "0002_solveattempt_savedpuzzle"),
    ]

    operations = [
        migrations.AddField(
            model_name="puzzle",
            name="modifiers_json",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.CreateModel(
            name="OCRImportJob",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("job_token", models.CharField(blank=True, max_length=64, unique=True)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("running", "Running"),
                            ("succeeded", "Succeeded"),
                            ("failed", "Failed"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("extracted_grid", models.CharField(blank=True, default="", max_length=81)),
                ("confidences_json", models.JSONField(blank=True, default=list)),
                ("error_message", models.TextField(blank=True, default="")),
                ("duration_ms", models.FloatField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "ordering": ["-created_at"],
            },
        ),
        migrations.AddIndex(
            model_name="ocrimportjob",
            index=models.Index(
                fields=["status", "created_at"],
                name="ocrjob_status_created_idx",
            ),
        ),
    ]
