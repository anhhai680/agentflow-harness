from django.db import models


class Article(models.Model):
    title = models.CharField(max_length=80)
    published = models.BooleanField(default=False)
