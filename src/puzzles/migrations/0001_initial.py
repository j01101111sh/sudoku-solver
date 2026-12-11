"""Initial migration creating Puzzle, SolveJob, and DailyChallenge models."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Puzzle",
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
                ("slug", models.SlugField(blank=True, max_length=32, unique=True)),
                (
                    "variant",
                    models.CharField(
                        choices=[("classic", "Classic"), ("killer", "Killer")],
                        default="classic",
                        max_length=16,
                    ),
                ),
                (
                    "canonical_hash",
                    models.CharField(blank=True, db_index=True, max_length=64),
                ),
                (
                    "givens",
                    models.CharField(
                        default="000000000000000000000000000000000000000000000000000000000000000000000000000000000",
                        max_length=81,
                    ),
                ),
                ("cages_json", models.JSONField(blank=True, default=list)),
                ("require_full_cage_coverage", models.BooleanField(default=True)),
                ("solution", models.CharField(blank=True, max_length=81, null=True)),
                (
                    "second_solution",
                    models.CharField(blank=True, max_length=81, null=True),
                ),
                (
                    "solution_status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("solved_unique", "Solved (Unique)"),
                            ("solved_multiple", "Solved (Multiple)"),
                            ("unsolvable", "Unsolvable"),
                            ("timeout", "Timeout"),
                        ],
                        default="pending",
                        max_length=24,
                    ),
                ),
                (
                    "difficulty_tier",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("easy", "Easy"),
                            ("medium", "Medium"),
                            ("hard", "Hard"),
                            ("expert", "Expert"),
                            ("diabolical", "Diabolical"),
                        ],
                        max_length=16,
                        null=True,
                    ),
                ),
                (
                    "difficulty_score",
                    models.PositiveIntegerField(blank=True, null=True),
                ),
                ("steps_json", models.JSONField(blank=True, default=list)),
                ("is_pool_puzzle", models.BooleanField(db_index=True, default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="puzzles",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
            },
        ),
        migrations.CreateModel(
            name="SolveJob",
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
                    "task_id",
                    models.CharField(blank=True, db_index=True, default="", max_length=128),
                ),
                (
                    "mode",
                    models.CharField(
                        choices=[
                            ("solve", "Solve"),
                            ("steps", "Steps"),
                            ("uniqueness", "Uniqueness"),
                        ],
                        default="solve",
                        max_length=16,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("running", "Running"),
                            ("succeeded", "Succeeded"),
                            ("failed", "Failed"),
                            ("timeout", "Timeout"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("error_message", models.TextField(blank=True, default="")),
                ("duration_ms", models.FloatField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                (
                    "puzzle",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="solve_jobs",
                        to="puzzles.puzzle",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
            },
        ),
        migrations.CreateModel(
            name="DailyChallenge",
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
                ("challenge_date", models.DateField(db_index=True)),
                (
                    "variant",
                    models.CharField(
                        choices=[("classic", "Classic"), ("killer", "Killer")],
                        default="classic",
                        max_length=16,
                    ),
                ),
                ("published_at", models.DateTimeField(auto_now_add=True)),
                (
                    "puzzle",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="daily_challenges",
                        to="puzzles.puzzle",
                    ),
                ),
            ],
            options={
                "ordering": ["-challenge_date", "variant"],
            },
        ),
        migrations.AddIndex(
            model_name="puzzle",
            index=models.Index(
                fields=["variant", "difficulty_tier", "is_pool_puzzle"],
                name="puzzle_pool_lookup_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="solvejob",
            index=models.Index(
                fields=["puzzle", "status"],
                name="solvejob_puzzle_status_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="dailychallenge",
            constraint=models.UniqueConstraint(
                fields=("challenge_date", "variant"),
                name="unique_daily_challenge_per_variant",
            ),
        ),
    ]
