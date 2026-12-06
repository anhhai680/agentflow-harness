from django.urls import include, path, re_path

from blog import views

article_patterns = [
    path("<int:pk>/", views.article_detail, name="article-detail"),
    path("", views.ArticleList.as_view(), name="article-list"),
]

urlpatterns = [
    path("articles/", include(article_patterns)),
    re_path(r"^archive/(?P<year>[0-9]+)/$", views.archive),
    re_path(r"^legacy/(\d+|new)/$", views.archive),
    path("shop/", include("blog.shop.urls")),
]
