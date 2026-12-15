from rest_framework import status, viewsets, generics, filters, mixins
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.views import APIView
from django.conf import settings
from rest_framework.permissions import IsAuthenticated,AllowAny
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import PermissionDenied, ValidationError as DRFValidationError
from django.db import transaction
from django.utils import timezone
from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.db.models import (
    DecimalField,
    ExpressionWrapper,
    F,
    Q,
    Sum,
    Value,
    Prefetch,
    Count
    
)
from django.db.models.functions import TruncMonth, Coalesce
from rest_framework.filters import SearchFilter
from .models import Company, Procedure, ArbitrationCase, CaseSequence, SystemBackup, GlobalBackup, Subject, CaseParty, CaseFile, CaseMeeting, CasePartyLawyer, CaseBudget, CasePayment, Specialty, ProceduralStage, CaseLocation, CaseObservation, CaseNotification
from .serializers import CompanySerializer, GlobalBackupSerializer, SystemBackupSerializer, ProcedureCreateSerializer, ArbitrationCaseListSerializer, FinancePaymentSerializer, UpdateCasePartySerializer, SubjectSerializer, ProcedureListSerializer, CaseMeetingSerializer, ArbitrationCaseSerializer, CaseFileSerializer, CreateCasePartySerializer, CasePartyLawyerSerializer, AssignLawyerSerializer, CasePaymentVoidSerializer, CaseBudgetReadSerializer, CaseBudgetWriteSerializer, CasePaymentReadSerializer, CasePaymentCreateSerializer, SpecialtySerializer, ProceduralStageSerializer, CaseLocationSerializer, CaseObservationSerializer, CaseNotificationSerializer
from .models import Company, Procedure, ProcedureEvaluation, ProcedureOpinion, ProcedurePayment, ArbitrationCase, CaseSequence, SystemBackup, GlobalBackup, Subject, CaseParty, CaseFile, CaseMeeting, CasePartyLawyer, CaseBudget, CasePayment, Specialty, ProceduralStage, CaseLocation, CaseObservation, CaseNotification
from .serializers import CompanySerializer, GlobalBackupSerializer, SystemBackupSerializer, ProcedureCreateSerializer, ProcedureReviewSubmissionSerializer,  ArbitrationCaseListSerializer, FinancePaymentSerializer, UpdateCasePartySerializer, SubjectSerializer, ProcedureListSerializer, CaseMeetingSerializer, ArbitrationCaseSerializer, CaseFileSerializer, CreateCasePartySerializer, CasePartyLawyerSerializer, AssignLawyerSerializer, CasePaymentVoidSerializer, CaseBudgetReadSerializer, CaseBudgetWriteSerializer, CasePaymentReadSerializer, CasePaymentCreateSerializer, SpecialtySerializer, ProceduralStageSerializer, CaseLocationSerializer, CaseObservationSerializer, CaseNotificationSerializer
from .utils import ProcedureFilter
from .services import create_arbitration_case
from .services import create_arbitration_case, start_procedure_review, submit_procedure_review
from django.core.exceptions import ValidationError

from django_filters.rest_framework import DjangoFilterBackend
from django.shortcuts import get_object_or_404
User = get_user_model()
from datetime import date, datetime
from collections import defaultdict
from decimal import Decimal
from django.utils.dateparse import parse_date
from django.template.loader import render_to_string
from django.http import HttpResponse, Http404, FileResponse
from weasyprint import HTML
from .emails import send_procedure_received_email, send_procedure_notification_email, send_procedure_evaluated_email

import subprocess
import os
import tarfile

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ZERO = Value(Decimal("0.00"), output_field=DecimalField(max_digits=14, decimal_places=2))
MONEY_FIELD = DecimalField(max_digits=14, decimal_places=2)
ZERO_MONEY = Value(Decimal("0.00"), output_field=MONEY_FIELD)

class CustomPagination(PageNumberPagination):

    page_size = 5  # Número de registros por página
    page_size_query_param = 'page_size'  # Permite cambiar el tamaño desde la URL
    max_page_size = 100  # Tamaño máximo permitido

class CompanyViewSet(viewsets.ModelViewSet):

    authentication_classes = [] 
    permission_classes = []    
    queryset = Company.objects.all()
    serializer_class = CompanySerializer

class SpecialtyViewSet(viewsets.ModelViewSet):

    queryset = Specialty.objects.all()
    serializer_class = SpecialtySerializer

class SubjectViewSet(viewsets.ModelViewSet):

    queryset = Subject.objects.all()
    serializer_class = SubjectSerializer

class ProceduralStageViewSet(viewsets.ModelViewSet):

    queryset = ProceduralStage.objects.all()
    serializer_class = ProceduralStageSerializer

class CaseLocationViewSet(viewsets.ModelViewSet):

    queryset = CaseLocation.objects.all()
    serializer_class = CaseLocationSerializer

class ProcedureViewSet(viewsets.ModelViewSet):
    
    queryset = Procedure.objects.prefetch_related("files").order_by("-created_at")
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend]
    filterset_class = ProcedureFilter

    def get_serializer_class(self):
        if self.action == "create":
            return ProcedureCreateSerializer
        return ProcedureListSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        return context

    def get_permissions(self):
        if self.action == "create":
            return [AllowAny()]

        return super().get_permissions()

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        procedure = serializer.save()

        transaction.on_commit(lambda: send_procedure_received_email(procedure))
        transaction.on_commit(lambda: send_procedure_notification_email(procedure))

        return Response(
            {
                "message": "Solicitud registrada exitosamente.",
                "id": procedure.pk,
                "code": procedure.code,
                "status": procedure.status,
                "created_at": procedure.created_at,
                "is_virtual": procedure.is_virtual,
            },
            status=status.HTTP_201_CREATED,
        )

    def _assert_review_role(self, request):
        if not (request.user.is_superuser or getattr(request.user, "role", None) in {"STAFF", "ADMIN"}):
            raise PermissionDenied("Solo funcionarios autorizados pueden revisar solicitudes.")

    @action(detail=True, methods=["post"], url_path="start-review", permission_classes=[IsAuthenticated])
    def start_review(self, request, pk=None):
        self._assert_review_role(request)
        try:
            procedure = start_procedure_review(pk, request.user)
        except ValidationError as exc:
            raise DRFValidationError(getattr(exc, "message_dict", exc.messages))
        return Response({
            "id": procedure.pk,
            "status": procedure.status,
            "reviewed_by": procedure.reviewed_by_id,
            "reviewed_at": procedure.reviewed_at,
            "review_deadline": procedure.review_deadline,
        })

    @transaction.atomic
    @action(
        detail=True,
        methods=["post"],
        url_path="evaluate",
        permission_classes=[IsAuthenticated],
    )
    def evaluate(self, request, pk=None):
        self._assert_review_role(request)

        # Bloquea la solicitud para evitar envíos duplicados en reintentos simultáneos.
        procedure_id = self.get_object().pk
        procedure = Procedure.objects.select_for_update().get(pk=procedure_id)
        is_new_evaluation = procedure.status == Procedure.Status.UNDER_REVIEW

        serializer = ProcedureReviewSubmissionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            evaluation, opinion, payment = submit_procedure_review(
                pk,
                request.user,
                serializer.validated_data["result"],
                serializer.validated_data.get("observation", ""),
                serializer.validated_data["opinion_file"],
                serializer.validated_data["amount"],
            )
        except ValidationError as exc:
            raise DRFValidationError(
                getattr(exc, "message_dict", exc.messages)
            )

        if is_new_evaluation:
            transaction.on_commit(
                lambda p=evaluation.procedure, e=evaluation, pay=payment:
                    send_procedure_evaluated_email(p, e, pay)
            )

        return Response(
            {
                "evaluation": {
                    "id": evaluation.pk,
                    "result": evaluation.result,
                    "observation": evaluation.observation,
                    "evaluated_by": evaluation.evaluated_by_id,
                    "evaluated_at": evaluation.evaluated_at,
                },
                "opinion": {
                    "id": opinion.pk,
                    "created_at": opinion.created_at,
                },
                "payment": {
                    "amount": payment.amount,
                    "status": payment.status,
                    "status_display": payment.get_status_display(),
                },
                "status": evaluation.procedure.status,
            },
            status=status.HTTP_201_CREATED,
        )
    
    @action(
        detail=False,
        methods=["get"],
        url_path="download-opinion",
        permission_classes=[AllowAny]
    )
    def download_opinion(self, request):

        code = request.query_params.get("code", "").strip()

        if not code:
            raise DRFValidationError({
                "code": "Ingresa el código de solicitud."
            })

        procedure = get_object_or_404(
            Procedure,
            code__iexact=code,
            is_annulled=False
        )

        payment = procedure.payments.filter(
            status=ProcedurePayment.Status.PAID
        ).order_by("-created_at").first()

        if payment is None:
            raise PermissionDenied(
                "Para descargar la opinión debes realizar el pago correspondiente."
            )

        opinion = procedure.opinions.order_by(
            "-created_at"
        ).first()

        if opinion is None:
            raise DRFValidationError(
                "La solicitud todavía no tiene una opinión emitida."
            )

        response = FileResponse(
            opinion.file.open("rb"),
            content_type="application/pdf"
        )

        response["Content-Disposition"] = (
            'attachment; filename="opinion.pdf"'
        )

        response["Cache-Control"] = "private, no-store"

        return response
        
    @action(
        detail=False,
        methods=["get"],
        url_path="lookup",
        permission_classes=[AllowAny]
    )
    def lookup(self, request):
        code = request.query_params.get("code", "").strip()

        if not code:
            raise DRFValidationError({
                "code": "Ingresa el código de solicitud."
            })

        procedure = get_object_or_404(
            Procedure,
            code__iexact=code,
            is_annulled=False
        )

        evaluation = procedure.evaluations.first()

        payment = procedure.payments.order_by(
            "-created_at"
        ).first()

        opinion = procedure.opinions.order_by(
            "-created_at"
        ).first()

        opinion_issued = opinion is not None

        payment_confirmed = (
            payment is not None
            and payment.status == ProcedurePayment.Status.PAID
        )

        can_download_opinion = (
            opinion_issued and payment_confirmed
        )

        return Response({
            "code": procedure.code,
            "created_at": procedure.created_at,
            "status": procedure.status,
            "status_display": procedure.get_status_display(),

            "review_deadline": procedure.review_deadline,

            "evaluation_result": evaluation.result if evaluation else None,
            "evaluation_result_display": (
                evaluation.get_result_display()
                if evaluation else None
            ),

            "opinion_issued": opinion_issued,

            "payment": ({
                "amount": payment.amount,
                "status": payment.status,
                "status_display": payment.get_status_display(),
            } if payment else None),

            "payment_required": opinion_issued and not payment_confirmed,
            "can_download_opinion": can_download_opinion,
        })

    @transaction.atomic
    @action(
        detail=True,
        methods=["post"],
        url_path="update-payment",
        permission_classes=[IsAuthenticated]
    )
    def update_payment(self, request, pk=None):
        procedure = Procedure.objects.select_for_update().get(pk=pk)

        paid = request.data.get("paid")

        if not isinstance(paid, bool):
            return Response(
                {"detail": "Debe indicar si el pago está realizado."},
                status=status.HTTP_400_BAD_REQUEST
            )

        payment = (
            ProcedurePayment.objects
            .select_for_update()
            .filter(procedure=procedure)
            .order_by("-pk")
            .first()
        )

        if not payment:
            return Response(
                {"detail": "Este procedimiento no tiene un registro de pago."},
                status=status.HTTP_404_NOT_FOUND
            )

        if payment.status == ProcedurePayment.Status.PAID and not paid:
            return Response(
                {"detail": "El pago ya fue confirmado y no puede revertirse."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Actualizar pago
        payment.status = (
            ProcedurePayment.Status.PAID
            if paid
            else ProcedurePayment.Status.PENDING
        )
        payment.save(update_fields=["status"])

        # Actualizar estado del procedimiento
        procedure.status = (
            Procedure.Status.CLOSED
            if paid
            else Procedure.Status.PAYMENT_PENDING
        )
        procedure.save(update_fields=["status"])

        return Response({
            "message": "Estado del pago actualizado correctamente.",
            "payment_status": payment.status,
            "procedure_status": procedure.status,
            "paid": paid
        })
    

    @action(detail=False, methods=["get"], url_path="dashboard")
    def dashboard(self, request):

        queryset = Procedure.objects.filter(
            is_annulled=False
        )

        statistics = queryset.aggregate(

            # Total de solicitudes
            total=Count("id"),

            # Solicitudes recibidas
            received=Count(
                "id",
                filter=Q(status=Procedure.Status.RECEIVED)
            ),

            under_review=Count("id", filter=Q(status=Procedure.Status.UNDER_REVIEW)),
            evaluated=Count("id", filter=Q(status=Procedure.Status.EVALUATED)),
          
            closed=Count("id", filter=Q(status=Procedure.Status.CLOSED)),

        )

        return Response(statistics)

class ArbitrationCaseViewSet(viewsets.ModelViewSet):
 
    serializer_class = ArbitrationCaseSerializer
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_fields = ["code"]

    search_fields = [
        "code",
    ]

    def get_queryset(self):

        queryset = (
            ArbitrationCase.objects
            .select_related("arbitrator","created_by")
            .prefetch_related("parties__user","parties__lawyer_assignments__lawyer","files_case","meetings")
        )

        user = self.request.user

        if not user.is_authenticated:
           
           return queryset.none()

        # Administradores y superusuarios tienen acceso general.
        if user.is_superuser or user.role == User.Role.ADMIN:
           
           return queryset

        # Solicitantes: solamente sus propios expedientes.
        # if user.role == User.Role.APPLICANT:

        #     return queryset.filter(
        #         parties__user=user
        #     ).distinct()

        # Usuarios con acceso restringido.
        if user.case_access_restricted:

            queryset = queryset.filter(user_accesses__user=user)

        return queryset.distinct()

    def create(self, request, *args, **kwargs):

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)

        headers = self.get_success_headers(serializer.data)
        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED,
            headers=headers,
        )

    def update(self, request, *args, **kwargs):

        partial = kwargs.pop("partial", False)
        instance = self.get_object()

        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)

        return Response(serializer.data)

    @action(detail=False, methods=["get"], url_path="lookup", permission_classes=[AllowAny])
    def lookup(self, request):
        code = request.query_params.get("code", "").strip()
        if not code:
            raise DRFValidationError({"code": "Ingresa el código de solicitud."})

        procedure = get_object_or_404(Procedure, code__iexact=code, is_annulled=False)
        evaluation = procedure.evaluations.first()
        payment = procedure.payments.order_by("-created_at").first()
        return Response({
            "code": procedure.code,
            "created_at": procedure.created_at,
            "status": procedure.status,
            "status_display": procedure.get_status_display(),
            "review_deadline": procedure.review_deadline,
            "evaluation_result": evaluation.result if evaluation else None,
            "evaluation_result_display": evaluation.get_result_display() if evaluation else None,
            "payment": ({
                "amount": payment.amount,
                "status": payment.status,
                "status_display": payment.get_status_display(),
            } if payment else None),
            "opinion_issued": procedure.opinions.exists(),
        })
    @action(detail=False, methods=["get"], url_path="dashboard")
    def dashboard(self, request):

        queryset = self.get_queryset()

        statistics = queryset.aggregate(

            # Total de expedientes
            total=Count("id"),

            # Expedientes activos / en trámite
            active=Count(
                "id",
                filter=Q(status=ArbitrationCase.Status.ACTIVE)
            ),

            # Expedientes concluidos
            closed=Count(
                "id",
                filter=Q(status=ArbitrationCase.Status.CLOSED)
            ),

            # Pendientes de asignación de árbitro
            pending_arbitrator=Count(
                "id",
                filter=Q(arbitrator__isnull=True)
            )

        )

        return Response({

            "total": statistics["total"],
            "active": statistics["active"],
            "pending_arbitrator": statistics["pending_arbitrator"],
            "closed": statistics["closed"]

        })

    @action(detail=False, methods=["get"], url_path="by-code")
    def by_code(self, request):

        code = request.query_params.get("code")

        if not code:
            return Response(
                {"detail": "Debe proporcionar el código del expediente."},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            expediente = self.get_queryset().get(code=code)

        except ArbitrationCase.DoesNotExist:
            return Response(
                {"detail": "No se encontró un expediente con ese código."},
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = self.get_serializer(expediente)

        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="close")
    def close_case(self, request, pk=None):
        case = self.get_object()

        if case.status == ArbitrationCase.Status.CLOSED:
            raise ValidationError({"detail": "El expediente ya está cerrado."})

        reason = request.data.get("closing_reason", "").strip()

        if not reason:
            raise ValidationError({
                "closing_reason": "Este campo es obligatorio para cerrar el expediente."
            })

        case.status = ArbitrationCase.Status.CLOSED
        case.closed_at = timezone.now()
        case.closing_reason = reason
        case.save(update_fields=[
            "status",
            "closed_at",
            "closing_reason",
        ])

        return Response(self.get_serializer(case).data)

    @action(detail=False, methods=["get"], url_path="code-preview")
    def code_preview(self, request):
        year = timezone.localdate().year

        sequence = CaseSequence.objects.filter(
            year=year
        ).values_list("last_number", flat=True).first()

        next_number = (sequence or 0) + 1

        return Response({
            "code": f"{next_number:03d}-{year}-CSA"
        })

    @action(detail=True, methods=["get"], url_path="access-pdf")
    def access_pdf(self, request, pk=None):
        case = self.get_object()

        def get_participants(role):
            parties = (
                case.parties
                .filter(role=role)
                .select_related("user")
            )

            return [
                {
                    "name": party.user.get_full_name().strip(),
                    "role": party.get_role_display(),
                    "username": party.user.username,
                    "email": party.user.email or "",
                }
                for party in parties
            ]

        html_content = render_to_string(
            "cases/access_pdf.html",
            {
                "case": case,
                "respondents": get_participants(
                    CaseParty.Role.RESPONDENT
                ),
                "claimants": get_participants(
                    CaseParty.Role.CLAIMANT
                ),
                "initial_password": "12345678",
                "system_url": settings.FRONTEND_URL
            },
        )

        pdf_file = HTML(
            string=html_content,
            base_url=request.build_absolute_uri("/"),
        ).write_pdf()

        response = HttpResponse(pdf_file, content_type="application/pdf")
        response["Content-Disposition"] = (
            f'inline; filename="accesos_{case.code}.pdf"'
        )
        return response

class ArbitrationCaseListView(generics.ListAPIView):

    queryset = ArbitrationCase.objects.all().order_by("-id")
    serializer_class = ArbitrationCaseListSerializer

class ArbitrationCaseFileViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):

    serializer_class = CaseFileSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_queryset(self):
        return CaseFile.objects.filter(
            case_id=self.kwargs["case_pk"]
        ).select_related("uploaded_by")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["case"] = get_object_or_404(
            ArbitrationCase,
            pk=self.kwargs["case_pk"],
        )
        return context

    def create(self, request, *args, **kwargs):
        case = get_object_or_404(
            ArbitrationCase,
            pk=self.kwargs["case_pk"],
        )

        # Un enlace llega como JSON.
        if request.data.get("storage_type") == CaseFile.StorageType.LINK:
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            return Response(
                self.get_serializer(instance).data,
                status=status.HTTP_201_CREATED,
            )

        # Los archivos llegan como multipart/form-data.
        files = request.FILES.getlist("files")

        if not files:
            return Response(
                {"files": "Selecciona al menos un archivo."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        created = []

        for uploaded_file in files:
            serializer = self.get_serializer(data={
                "storage_type": CaseFile.StorageType.FILE,
                "file": uploaded_file,
                "description": request.data.get("description", ""),
            })
            serializer.is_valid(raise_exception=True)
            created.append(serializer.save())

        return Response(
            self.get_serializer(created, many=True).data,
            status=status.HTTP_201_CREATED,
        )

class ArbitrationCaseMeetingViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = CaseMeetingSerializer

    def get_queryset(self):
        return CaseMeeting.objects.filter(
            case_id=self.kwargs["case_pk"]
        ).select_related("created_by")

    def perform_create(self, serializer):
        case = get_object_or_404(
            ArbitrationCase,
            pk=self.kwargs["case_pk"],
        )
        serializer.save(case=case, created_by=self.request.user)

class ArbitrationCaseObservationViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = CaseObservationSerializer

    def get_queryset(self):
        return CaseObservation.objects.filter(
            case_id=self.kwargs["case_pk"]
        ).select_related("created_by")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["case"] = get_object_or_404(ArbitrationCase, pk=self.kwargs["case_pk"])
        return context

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        case = get_object_or_404(ArbitrationCase, pk=self.kwargs["case_pk"])
        is_many = isinstance(request.data, list)
        serializer = self.get_serializer(data=request.data, many=is_many)
        serializer.is_valid(raise_exception=True)
        observations = serializer.save(case=case, created_by=request.user)
        return Response(
            self.get_serializer(observations, many=is_many).data,
            status=status.HTTP_201_CREATED,
        )

class ArbitrationCaseNotificationViewSet(
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = CaseNotificationSerializer
    parser_classes = [MultiPartParser, FormParser]

    def get_queryset(self):
        return CaseNotification.objects.filter(
            case_id=self.kwargs["case_pk"]
        ).select_related("uploaded_by")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["case"] = get_object_or_404(ArbitrationCase, pk=self.kwargs["case_pk"])
        return context

    def create(self, request, *args, **kwargs):
        files = request.FILES.getlist("files") or request.FILES.getlist("file")
        if not files:
            return Response({"files": "Adjunta al menos un archivo PDF."}, status=status.HTTP_400_BAD_REQUEST)

        context = self.get_serializer_context()
        serializers_to_save = [
            self.get_serializer(data={"file": uploaded_file, "description": request.data.get("description", "")}, context=context)
            for uploaded_file in files
        ]
        for serializer in serializers_to_save:
            serializer.is_valid(raise_exception=True)

        created = [serializer.save() for serializer in serializers_to_save]
        return Response(self.get_serializer(created, many=True, context=context).data, status=status.HTTP_201_CREATED)
   
class CreateCasePartyView(APIView):
        
        def post(self, request, case_id):
            case = get_object_or_404(ArbitrationCase, pk=case_id)

            serializer = CreateCasePartySerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            data = serializer.validated_data

            with transaction.atomic():
                user = User.objects.create_user(
                    username=data["username"],
                    password=data["password"],
                    email=data.get("email") or None,
                    first_name=data["first_name"],
                    last_name=data["last_name"],
                    phone=data.get("phone") or "",
                    business_name=data.get("business_name") or "",
                    document_type=data.get("document_type") or "",
                    document_number=data.get("document_number") or "",
                    address=data.get("address") or "",
                    role=User.Role.APPLICANT,
                )

                case_party = CaseParty.objects.create(
                    case=case,
                    user=user,
                    role=data["case_role"],
                )

            return Response(
                {
                    "id": case_party.id,
                    "case": case.id,
                    "case_code": case.code,
                    "user": {
                        "id": user.id,
                        "username": user.username,
                        "email": user.email,
                        "first_name": user.first_name,
                        "last_name": user.last_name,
                        "business_name": user.business_name,
                        "document_type": user.document_type,
                        "document_number": user.document_number,
                    },
                    "role": case_party.role,
                },
                status=status.HTTP_201_CREATED,
            )

class UpdateCasePartyView(APIView):

    def patch(self, request, case_id, case_party_id):

        case_party = get_object_or_404(
            CaseParty.objects.select_related("user"),
            pk=case_party_id,
            case_id=case_id,
        )

        serializer = UpdateCasePartySerializer(
            case_party.user,
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            user = serializer.save()

            if "case_role" in request.data:
                case_party.role = request.data["case_role"]
                case_party.save(update_fields=["role"])

        return Response({
            "id": case_party.id,
            "case": case_party.case_id,
            "user": {
                "id": user.id,
                "username": user.username,
                "email": user.email,
                "first_name": user.first_name,
                "last_name": user.last_name,
            },
            "role": case_party.role,
        })

class DeleteCasePartyView(APIView):

    def delete(self, request, case_id, case_party_id):

        case_party = get_object_or_404(CaseParty.objects.select_related("user"), pk=case_party_id, case_id=case_id)
        user = case_party.user

        with transaction.atomic():

            case_party.delete()

            if not user.case_participations.exists():
               user.delete()

        return Response(status=status.HTTP_204_NO_CONTENT)
    
class CasePartyLawyerListCreateAPIView(APIView):

    def get_case_party(self, case_party_id):
        return get_object_or_404(
            CaseParty.objects.select_related("case", "user"),
            pk=case_party_id,
        )

    def get(self, request, case_party_id):
        case_party = self.get_case_party(case_party_id)

        assignments = (
            CasePartyLawyer.objects
            .filter(case_party=case_party)
            .select_related("lawyer", "case_party")
            .order_by("-created_at")
        )

        return Response(
            CasePartyLawyerSerializer(assignments, many=True).data
        )

    def post(self, request, case_party_id):

        case_party = self.get_case_party(case_party_id)

        serializer = AssignLawyerSerializer(
            data=request.data,
            context={"case_party": case_party},
        )
        serializer.is_valid(raise_exception=True)

        assignment = serializer.save()

        return Response(
            CasePartyLawyerSerializer(assignment).data,
            status=status.HTTP_201_CREATED,
        )

    def delete(self, request, case_party_id, assignment_id):
        case_party = self.get_case_party(case_party_id)
        assignment = get_object_or_404(
            CasePartyLawyer,
            pk=assignment_id,
            case_party=case_party,
            status=CasePartyLawyer.Status.ACTIVE,
        )
        assignment.status = CasePartyLawyer.Status.WITHDRAWN
        assignment.ended_at = timezone.localdate()
        assignment.save(update_fields=["status", "ended_at"])

        return Response(CasePartyLawyerSerializer(assignment).data)

class CaseBudgetAPIView(APIView):

    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request, case_id):

        get_object_or_404(ArbitrationCase, pk=case_id)

        budget = (
            CaseBudget.objects
            .filter(case_id=case_id)
            .prefetch_related("payments")
            .first()
        )

        if budget is None:
            return Response(
                {"detail": "Este expediente aún no tiene presupuesto."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(
            CaseBudgetReadSerializer(
                budget,
                context={"request": request},
            ).data
        )

    def post(self, request, case_id):

        print("CONTENT TYPE:", request.content_type)
        print("DATA:", request.data)
        print("FILES:", request.FILES)
        print("ARCHIVO:", request.FILES.get("initial_budget_file"))

        serializer = CaseBudgetWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        print("REQUEST FILES:", request.FILES.keys())
        print("VALIDATED DATA:", serializer.validated_data)
        print(
            "ARCHIVO VALIDADO:",
            serializer.validated_data.get("initial_budget_file")
        )

        if not serializer.validated_data.get("initial_budget_file"):
            raise ValidationError({
                "initial_budget_file": [
                    "Adjunta el PDF del presupuesto inicial."
                ]
            })

        with transaction.atomic():

            case = get_object_or_404(
                ArbitrationCase.objects.select_for_update(),
                pk=case_id
            )

            if CaseBudget.objects.filter(case=case).exists():
                raise ValidationError({
                    "detail": "El expediente ya tiene un presupuesto."
                })

            budget = serializer.save(
                case=case,
                created_by=request.user
            )

        return Response(
            CaseBudgetReadSerializer(
                budget,
                context={"request": request}
            ).data,
            status=status.HTTP_201_CREATED
        )

    def patch(self, request, case_id):
        serializer = CaseBudgetWriteSerializer(
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            budget = get_object_or_404(
                CaseBudget.objects.select_for_update(),
                case_id=case_id,
            )

            total_paid = budget.total_paid
            new_amount = serializer.validated_data.get(
                "total_amount",
                budget.total_amount,
            )
            new_currency = serializer.validated_data.get(
                "currency",
                budget.currency,
            )

            if new_amount < total_paid:
                raise ValidationError({
                    "total_amount": (
                        "El presupuesto no puede ser menor que el monto "
                        "ya pagado."
                    )
                })

            if new_currency != budget.currency and total_paid > 0:
                raise ValidationError({
                    "currency": (
                        "No se puede cambiar la moneda después de registrar "
                        "pagos."
                    )
                })

            for field, value in serializer.validated_data.items():
                setattr(budget, field, value)

            budget.updated_by = request.user
            budget.save()

        budget = CaseBudget.objects.prefetch_related("payments").get(pk=budget.pk)

        return Response(
            CaseBudgetReadSerializer(
                budget,
                context={"request": request},
            ).data
        )

class CasePaymentListCreateAPIView(APIView):
   
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_budget(self, case_id):
        return get_object_or_404(
            CaseBudget.objects.select_related("case"),
            case_id=case_id,
        )

    def get(self, request, case_id):
        budget = self.get_budget(case_id)
        payments = budget.payments.all()

        return Response(
            CasePaymentReadSerializer(
                payments,
                many=True,
                context={"request": request},
            ).data
        )

    def post(self, request, case_id):
        serializer = CasePaymentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            budget = get_object_or_404(
                CaseBudget.objects.select_for_update(),
                case_id=case_id,
            )

            amount = serializer.validated_data["amount"]
            balance = budget.balance

            if amount > balance:
                raise ValidationError({
                    "amount": (
                        f"El pago supera el saldo disponible "
                        f"({balance} {budget.currency})."
                    )
                })

            payment = serializer.save(
                budget=budget,
                created_by=request.user,
            )

        return Response(
            CasePaymentReadSerializer(
                payment,
                context={"request": request},
            ).data,
            status=status.HTTP_201_CREATED,
        )

class CasePaymentVoidAPIView(APIView):

    def post(self, request, case_id, payment_id):
        serializer = CasePaymentVoidSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            payment = get_object_or_404(
                CasePayment.objects.select_for_update(),
                pk=payment_id,
                budget__case_id=case_id,
            )

            if payment.status == CasePayment.Status.VOIDED:
                raise ValidationError({
                    "detail": "Este pago ya está anulado."
                })

            payment.status = CasePayment.Status.VOIDED
            payment.void_reason = serializer.validated_data["reason"]
            payment.voided_at = timezone.now()
            payment.voided_by = request.user
            payment.updated_by = request.user
            payment.save(update_fields=[
                "status",
                "void_reason",
                "voided_at",
                "voided_by",
                "updated_by",
                "updated_at",
            ])

        return Response(
            CasePaymentReadSerializer(
                payment,
                context={"request": request},
            ).data
        )

class CasePaymentReceiptAPIView(APIView):
    
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, case_id, payment_id):

        payment = get_object_or_404(
            CasePayment,
            pk=payment_id,
            budget__case_id=case_id,
        )

        if payment.status == CasePayment.Status.VOIDED:
            raise ValidationError({
                "detail": "No puedes adjuntar comprobantes a un pago anulado."
            })

        file = request.FILES.get("invoice")

        if not file:
            raise ValidationError({
                "invoice": "Debes adjuntar un comprobante."
            })

        allowed_types = [
            "application/pdf",
            "image/jpeg",
            "image/png",
        ]

        if file.content_type not in allowed_types:
            raise ValidationError({
                "invoice": "Formato no permitido."
            })

        if file.size > 5 * 1024 * 1024:
            raise ValidationError({
                "invoice": "El archivo no debe superar los 5 MB."
            })

        payment.invoice = file
        payment.updated_by = request.user

        payment.save(update_fields=[
            "invoice",
            "updated_by",
            "updated_at",
        ])

        return Response(
            CasePaymentReadSerializer(
                payment,
                context={"request": request},
            ).data,
            status=status.HTTP_200_OK,
        )

class PaymentsReportPDFView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request):
        payments = (
            CasePayment.objects
            .select_related(
                "budget",
                "budget__case",
                "created_by",
                "voided_by",
            )
            .order_by("-paid_at", "-created_at")
        )

        # Filtro por expediente
        code = request.query_params.get("code")
        if code:
            payments = payments.filter(
                budget__case__code__icontains=code
            )

        # Filtro por fechas
        date_from = request.query_params.get("date_from")
        date_to = request.query_params.get("date_to")

        if date_from:
            parsed_from = parse_date(date_from)
            if not parsed_from:
                raise ValidationError({
                    "date_from": "Usa el formato YYYY-MM-DD."
                })
            payments = payments.filter(paid_at__gte=parsed_from)

        if date_to:
            parsed_to = parse_date(date_to)
            if not parsed_to:
                raise ValidationError({
                    "date_to": "Usa el formato YYYY-MM-DD."
                })
            payments = payments.filter(paid_at__lte=parsed_to)

        # Filtro por estado
        status_filter = request.query_params.get("status")
        if status_filter:
            valid_statuses = CasePayment.Status.values
            if status_filter not in valid_statuses:
                raise ValidationError({
                    "status": "Estado de pago no válido."
                })
            payments = payments.filter(status=status_filter)

        # Totales separados por moneda
        totals = defaultdict(lambda: {
            "budget": Decimal("0.00"),
            "paid": Decimal("0.00"),
            "voided": Decimal("0.00"),
            "balance": Decimal("0.00"),
        })

        # Obtener presupuestos relacionados con los pagos filtrados.
        budgets = {
            budget.id: budget
            for budget in (
                payment.budget for payment in payments
            )
        }

        for budget in budgets.values():
            currency = budget.currency
            totals[currency]["budget"] += budget.total_amount
            totals[currency]["paid"] += budget.total_paid
            totals[currency]["balance"] += budget.balance

        for payment in payments:
            if payment.status == CasePayment.Status.VOIDED:
                totals[payment.budget.currency]["voided"] += payment.amount

        context = {
            "payments": payments,
            "totals": dict(totals),
            "date_from": date_from or "",
            "date_to": date_to or "",
            "code": code or "",
            "status_filter": status_filter or "",
            "generated_at": timezone.localtime(),
        }

        html_string = render_to_string("reports/payments_report.html",
            context,
            request=request,
        )

        pdf = HTML(
            string=html_string,
            base_url=request.build_absolute_uri("/"),
        ).write_pdf()

        response = HttpResponse(
            pdf,
            content_type="application/pdf",
        )
        response["Content-Disposition"] = (
            'inline; filename="reporte_pagos.pdf"'
        )
        return response

class AccountingDashboardView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request):

        # Solo presupuestos en soles
        budgets = (
            CaseBudget.objects
            .filter(currency=CaseBudget.Currency.PEN)
            .select_related("case")
            .annotate(
                paid_total=Coalesce(
                    Sum(
                        "payments__amount",
                        filter=Q(
                            payments__status=CasePayment.Status.ACTIVE
                        ),
                    ),
                    Decimal("0.00"),
                    output_field=DecimalField(
                        max_digits=14,
                        decimal_places=2,
                    ),
                )
            )
            .annotate(
                raw_balance=ExpressionWrapper(
                    F("total_amount") - F("paid_total"),
                    output_field=DecimalField(
                        max_digits=14,
                        decimal_places=2,
                    ),
                )
            )
        )

        # RESUMEN FINANCIERO
        total_collected = (
            budgets.aggregate(
                total=Sum("paid_total")
            )["total"] or Decimal("0.00")
        )

        total_pending = (
            budgets.filter(raw_balance__gt=0)
            .aggregate(
                total=Sum("raw_balance")
            )["total"] or Decimal("0.00")
        )

        currency_totals = [{
            "currency": "PEN",
            "currency_label": "Soles",
            "total_collected": str(total_collected),
            "total_pending": str(total_pending),
        }]

        # SALDOS PENDIENTES POR EXPEDIENTE
        pending_budgets = (
            budgets
            .filter(raw_balance__gt=0)
            .order_by("-raw_balance", "-case__created_at")
        )

        cases = [
            {
                "case_id": budget.case_id,
                "case_code": budget.case.code,
                "subject": budget.case.subject.name,
                "pending_amount": str(budget.raw_balance),
                "currency": "PEN",
            }
            for budget in pending_budgets
        ]

        pending_by_currency = [{
            "currency": "PEN",
            "currency_label": "Soles",
            "cases": cases,
        }]

        # TOP 10 EXPEDIENTES CON MAYOR DEUDA
        top_debts = (
            budgets
            .filter(raw_balance__gt=0)
            .order_by("-raw_balance", "-case__created_at")[:10]
        )

        highest_debt_cases = [
            {
                "case_id": budget.case_id,
                "case_code": budget.case.code,
                "subject": budget.case.subject.name,
                "currency": "PEN",
                "budget_total": str(budget.total_amount),
                "paid_total": str(budget.paid_total),
                "pending_amount": str(budget.raw_balance),
                "created_at": budget.case.created_at.isoformat(),
            }
            for budget in top_debts
        ]

        return Response({
            "currency_totals": currency_totals,
            "pending_by_currency": pending_by_currency,
            "highest_debt_cases": highest_debt_cases,
        })

class FinanceAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        # Trae todos los presupuestos junto con sus pagos activos
        # para calcular los totales y listar los saldos pendientes.
        budgets = (
            CaseBudget.objects
            .select_related("case", "case__subject")
            .prefetch_related(
                Prefetch(
                    "payments",
                    queryset=CasePayment.objects.filter(
                        status=CasePayment.Status.ACTIVE
                    ),
                    to_attr="active_payments",
                )
            )
            .order_by("case__code")
        )

        currency_totals = defaultdict(
            lambda: {
                "total_collected": Decimal("0.00"),
                "total_pending": Decimal("0.00"),
            }
        )
        pending_by_currency = defaultdict(list)
        debt_cases = []

        for budget in budgets:
            paid_total = sum(
                (payment.amount for payment in budget.active_payments),
                Decimal("0.00"),
            )
            pending_amount = budget.total_amount - paid_total

            # Si hubiera datos inconsistentes que generasen saldo negativo,
            # no se contabilizan como deuda pendiente.
            pending_for_summary = max(pending_amount, Decimal("0.00"))

            currency_totals[budget.currency]["total_collected"] += paid_total
            currency_totals[budget.currency]["total_pending"] += pending_for_summary

            if pending_amount > 0:
                pending_by_currency[budget.currency].append({
                    "case_id": budget.case_id,
                    "case_code": budget.case.code,
                    "subject": str(budget.case.subject),
                    "pending_amount": pending_amount,
                    "currency": budget.currency,
                })

                debt_cases.append({
                    "case_id": budget.case_id,
                    "case_code": budget.case.code,
                    "subject": str(budget.case.subject),
                    "currency": budget.currency,
                    "budget_total": budget.total_amount,
                    "paid_total": paid_total,
                    "pending_amount": pending_amount,
                    "created_at": budget.created_at,
                })

        # Agrupa los resúmenes por moneda.
        currency_labels = dict(CaseBudget.Currency.choices)

        currency_totals_data = [
            {
                "currency": currency,
                "currency_label": currency_labels.get(currency, currency),
                "total_collected": values["total_collected"],
                "total_pending": values["total_pending"],
            }
            for currency, values in sorted(currency_totals.items())
        ]

        pending_by_currency_data = [
            {
                "currency": currency,
                "currency_label": currency_labels.get(currency, currency),
                "cases": sorted(
                    cases,
                    key=lambda item: item["pending_amount"],
                    reverse=True,
                ),
            }
            for currency, cases in sorted(pending_by_currency.items())
        ]

        highest_debt_cases = sorted(
            debt_cases,
            key=lambda item: item["pending_amount"],
            reverse=True,
        )[:10]

        # Lista de pagos activos para el detalle financiero.
        parties_queryset = CaseParty.objects.select_related("user")

        payments = (
            CasePayment.objects
            .filter(status=CasePayment.Status.ACTIVE)
            .select_related("budget", "budget__case", "budget__case__subject")
            .prefetch_related(
                Prefetch(
                    "budget__case__parties",
                    queryset=parties_queryset,
                )
            )
            .order_by("-paid_at", "-created_at")
        )

        return Response({
            "currency_totals": currency_totals_data,
            "pending_by_currency": pending_by_currency_data,
            "highest_debt_cases": highest_debt_cases,
            "payments": FinancePaymentSerializer(
                payments,
                many=True,
                context={"request": request},
            ).data,
        })

class FinancePaymentsExcelAPIView(APIView):
    
    permission_classes = [IsAuthenticated]

    def get(self, request):
        parties_queryset = CaseParty.objects.select_related("user")

        payments = (
            CasePayment.objects
            .filter(status=CasePayment.Status.ACTIVE)
            .select_related("budget", "budget__case")
            .prefetch_related(
                Prefetch(
                    "budget__case__parties",
                    queryset=parties_queryset,
                )
            )
            .order_by("-paid_at", "-created_at")
        )

        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Pagos"

        headers = [
            "Concepto",
            "Código de factura",
            "Fecha",
            "Expediente",
            "Monto",
            "Parte",
        ]
        worksheet.append(headers)

        for cell in worksheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill(
                fill_type="solid",
                fgColor="1F4E78",
            )
            cell.alignment = Alignment(horizontal="center")

        for payment in payments:
            parties = payment.budget.case.parties.all()

            claimants = [
                self._nombre_parte(party)
                for party in parties
                if party.role == CaseParty.Role.CLAIMANT
            ]
            respondents = [
                self._nombre_parte(party)
                for party in parties
                if party.role == CaseParty.Role.RESPONDENT
            ]

            parte_text = (
                f"Demandante: {', '.join(claimants) or '—'}; "
                f"Demandado: {', '.join(respondents) or '—'}"
            )

            worksheet.append([
                payment.get_concept_display(),
                payment.reference or "",
                payment.paid_at,
                payment.budget.case.code,
                float(payment.amount),
                parte_text,
            ])

        # Formato de fecha y monto.
        for row in worksheet.iter_rows(min_row=2):
            row[2].number_format = "dd/mm/yyyy"
            row[4].number_format = '#,##0.00'

        # Ajustes para que el archivo sea cómodo de leer.
        column_widths = {
            1: 34,
            2: 22,
            3: 14,
            4: 22,
            5: 16,
            6: 60,
        }
        for column, width in column_widths.items():
            worksheet.column_dimensions[get_column_letter(column)].width = width

        worksheet.freeze_panes = "A2"
        worksheet.auto_filter.ref = worksheet.dimensions

        filename_date = timezone.localdate().strftime("%Y-%m-%d")
        filename = f"reporte_pagos_{filename_date}.xlsx"

        response = HttpResponse(
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            )
        )
        response["Content-Disposition"] = (
            f'attachment; filename="{filename}"'
        )

        workbook.save(response)
        return response

    @staticmethod
    def _nombre_parte(party):
        user = party.user

        if hasattr(user, "get_full_name"):
            nombre = user.get_full_name().strip()
            if nombre:
                return nombre

        return str(user)

class ArbitrationDashboardView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request):

        now = timezone.now()
        today = timezone.localdate()

        # ==================================
        # 1. EXPEDIENTES ACTIVOS
        # ==================================

        active_cases = ArbitrationCase.objects.filter(
            status=ArbitrationCase.Status.ACTIVE
        ).count()

        # ==================================
        # 2. EXPEDIENTES VENCIDOS
        # ==================================

        overdue_cases = ArbitrationCase.objects.filter(
            status=ArbitrationCase.Status.ACTIVE,
            date_of_due__lt=today
        ).count()

        # ==================================
        # 3. OBSERVACIONES REGISTRADAS
        # ==================================

        observations = CaseObservation.objects.count()

        # ==================================
        # 4. AUDIENCIAS
        # ==================================

        meetings = CaseMeeting.objects.filter(
            scheduled_at__gte=now
        )

        total_meetings = meetings.count()

        # Audiencias de esta semana
        week_end = today + timezone.timedelta(days=7)

        weekly_meetings = meetings.filter(
            scheduled_at__date__lte=week_end
        ).count()

        # Próximas tres audiencias
        upcoming_meetings = meetings.select_related(
            "case"
        ).order_by(
            "scheduled_at"
        )[:3]

        meetings_data = [
            {
                "id": meeting.id,
                "subject": meeting.subject,
                "case_code": meeting.case.code,
                "scheduled_at": meeting.scheduled_at,
                "link": meeting.link,
            }
            for meeting in upcoming_meetings
        ]

        # ==================================
        # RESPUESTA
        # ==================================

        return Response({

            "summary": {
                "active_cases": active_cases,
                "pending_cases": overdue_cases,
                "observations": observations,
                "upcoming_meetings": total_meetings,
                "weekly_meetings": weekly_meetings,
            },

            "upcoming_meetings": meetings_data,

        })

# BACKUP

class GlobalBackupView(APIView):

    def get(self, request):

        backups = GlobalBackup.objects.all().order_by("-created_at")
        serializer = GlobalBackupSerializer(backups, many=True)
        return Response(serializer.data)

    def post(self, request):

        user = request.user.username if request.user.is_authenticated else "manual"

        call_command("bd_backup", user=user)

        return Response( {"message": "Backup global iniciado"}, status=status.HTTP_201_CREATED)
       
class GlobalBackupDownloadView(APIView):

    def get(self, request, backup_id):

        try:
            backup = GlobalBackup.objects.get(id=backup_id)

        except GlobalBackup.DoesNotExist:

            raise Http404("Backup no encontrado")

        if not os.path.exists(backup.file_path):

            raise Http404("Archivo no existe en el servidor")

        response = FileResponse(
            open(backup.file_path, "rb"),
            as_attachment=True,
            filename=backup.file_name
        )

        return response

class BackupCreateView(APIView):

    def post(self, request):

        # Carpeta origen: todo MEDIA
        source = settings.MEDIA_ROOT

        # Nombre del backup
        filename = f"media_manual_{datetime.now().strftime('%Y%m%d_%H%M%S')}.tar.gz"

        # Carpeta destino
        backup_dir = os.path.join(settings.BACKUP_ROOT, "manual")
        os.makedirs(backup_dir, exist_ok=True)

        destination = os.path.join(backup_dir, filename)

        # Crear backup de toda la carpeta media
        with tarfile.open(destination, "w:gz") as tar:
            tar.add(source, arcname="media")

        # Tamaño del archivo
        size = os.path.getsize(destination)

        # Registrar backup
        backup = SystemBackup.objects.create(
            file_path=destination,
            size=size,
            backup_type="manual"
        )

        return Response({
            "message": "Backup de MEDIA creado correctamente",
            "backup_id": backup.id,
            "filename": filename,
            "size": size
        })
    
class BackupListView(generics.ListAPIView):

    queryset = SystemBackup.objects.all()
    serializer_class = SystemBackupSerializer

class BackupDownloadView(APIView):

    def get(self, request, pk):

        try:
            backup = SystemBackup.objects.get(pk=pk)
        except SystemBackup.DoesNotExist:
            raise Http404

        if not os.path.exists(backup.file_path):
            raise Http404("Archivo no existe")

        return FileResponse(
            open(backup.file_path, "rb"),
            as_attachment=True,
            filename=backup.filename
        )