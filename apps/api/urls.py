from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("customers", views.CustomerViewSet)
router.register("products", views.ProductViewSet)
router.register("enrollments", views.EnrollmentViewSet)
router.register("tasks", views.ServiceTaskViewSet, basename="task")

urlpatterns = router.urls
