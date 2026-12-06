from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views import View

from blog.models import Article


def article_detail(request, pk):
    article = get_object_or_404(Article, pk=pk)
    return JsonResponse({"title": article.title})


def archive(request, year):
    return JsonResponse({"year": year})


def cart(request):
    return JsonResponse({"items": []})


class ArticleList(View):
    def get(self, request):
        found = Article.objects.filter(published=True)
        return JsonResponse({"count": len(found)})

    def post(self, request):
        Article.objects.create(title=request.POST["title"])
        return JsonResponse({}, status=201)
