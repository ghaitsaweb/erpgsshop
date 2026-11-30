from django.conf import settings
import django.core.validators
from django.db import migrations, models
import django.db.models.deletion
from decimal import Decimal


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0047_attendance_recompute_parity"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="worklocation",
            name="latitude",
            field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name="worklocation",
            name="longitude",
            field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name="worklocation",
            name="radius_meters",
            field=models.PositiveIntegerField(
                default=0,
                help_text="Attendance geofence radius in meters; zero records GPS without restricting distance.",
            ),
        ),
        migrations.AddField(
            model_name="hrsetting",
            name="allow_out_of_radius_attendance",
            field=models.BooleanField(
                default=False,
                help_text="Allow GPS punches outside the configured radius when the employee enters a reason.",
            ),
        ),
        migrations.AddField(
            model_name="hrsetting",
            name="face_similarity_threshold",
            field=models.DecimalField(
                decimal_places=4,
                default=Decimal("0.8000"),
                help_text="Minimum face similarity from 0.0 to 1.0.",
                max_digits=5,
                validators=[
                    django.core.validators.MinValueValidator(Decimal("0")),
                    django.core.validators.MaxValueValidator(Decimal("1")),
                ],
            ),
        ),
        migrations.AddField(
            model_name="hrsetting",
            name="use_face_recognition",
            field=models.BooleanField(
                default=False,
                help_text="Require an enrolled face and live camera verification for self-service attendance.",
            ),
        ),
        migrations.AddField(
            model_name="facerecognitionprofile",
            name="enrolled_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="enrolled_face_profiles",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="facerecognitionprofile",
            name="face_descriptor",
            field=models.JSONField(blank=True, default=list, editable=False),
        ),
        migrations.AddField(
            model_name="facerecognitionprofile",
            name="face_image_content",
            field=models.BinaryField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="facerecognitionprofile",
            name="face_image_content_type",
            field=models.CharField(blank=True, editable=False, max_length=40),
        ),
        migrations.AddField(
            model_name="facerecognitionprofile",
            name="image_digest",
            field=models.CharField(blank=True, editable=False, max_length=64),
        ),
        migrations.AddField(
            model_name="rawattendance",
            name="distance_to_location_meters",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="rawattendance",
            name="face_image_content",
            field=models.BinaryField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="rawattendance",
            name="face_image_content_type",
            field=models.CharField(blank=True, editable=False, max_length=40),
        ),
        migrations.AddField(
            model_name="rawattendance",
            name="gps_accuracy",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name="rawattendance",
            name="inside_geofence",
            field=models.BooleanField(blank=True, null=True),
        ),
    ]
