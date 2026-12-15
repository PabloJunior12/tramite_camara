
from django.utils import timezone
from django.db.models import Q
from django.core.exceptions import ValidationError
from django.db import transaction
from .models import Procedure, ProcedureEvaluation, ProcedureOpinion, ProcedurePayment, ArbitrationCase, CaseSequence


@transaction.atomic
def create_arbitration_case(user, **case_data):
    year = timezone.localdate().year

    sequence, _ = CaseSequence.objects.get_or_create(
        year=year,
        defaults={"last_number": 0},
    )

    sequence = CaseSequence.objects.select_for_update().get(
        pk=sequence.pk
    )

    sequence.last_number += 1
    sequence.save(update_fields=["last_number"])

    case = ArbitrationCase.objects.create(
        code=f"{sequence.last_number:03d}-{year}-CCH",
        created_by=user,
        **case_data,
    )

    return case
from datetime import timedelta
from django.core.exceptions import ValidationError
from .models import ProcedureEvaluation

REVIEW_DAYS = 5

@transaction.atomic
def start_procedure_review(procedure_id, reviewer):
    procedure = Procedure.objects.select_for_update().get(pk=procedure_id)
    if procedure.status not in {Procedure.Status.RECEIVED}:
        raise ValidationError("Solo se puede iniciar la revisión de una solicitud recibida o subsanada.")
    started_at = timezone.now()
    procedure.status = Procedure.Status.UNDER_REVIEW
    procedure.reviewed_by = reviewer
    procedure.reviewed_at = started_at
    procedure.review_deadline = started_at + timedelta(days=REVIEW_DAYS)
    procedure.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_deadline"])
    return procedure

@transaction.atomic
def submit_procedure_review(procedure_id, reviewer, result, observation, opinion_file, amount):
    from decimal import Decimal, InvalidOperation

    procedure = Procedure.objects.select_for_update().get(pk=procedure_id)
    observation = observation.strip()
    try:
        amount = Decimal(amount).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({"amount": "Ingresa un monto válido."})
    if amount <= 0:
        raise ValidationError({"amount": "El monto debe ser mayor que cero."})

    # Reintentos de la misma petición devuelven el registro ya creado.
    latest = procedure.evaluations.first()
    existing_opinion = procedure.opinions.first()
    existing_payment = procedure.payments.filter(status=ProcedurePayment.Status.PENDING).first()
    if procedure.status == Procedure.Status.PAYMENT_PENDING:
        if latest and latest.result == result and latest.observation == observation and existing_opinion and existing_payment and existing_payment.amount == amount:
            return latest, existing_opinion, existing_payment
        raise ValidationError("La solicitud ya tiene un pago pendiente.")
    if procedure.status != Procedure.Status.UNDER_REVIEW:
        raise ValidationError("La solicitud debe estar en revisión para completar la evaluación.")

    evaluation = ProcedureEvaluation.objects.create(
        procedure=procedure,
        result=result,
        observation=observation,
        evaluated_by=reviewer,
    )
    opinion = ProcedureOpinion.objects.create(
        procedure=procedure,
        file=opinion_file,
        uploaded_by=reviewer,
    )
    payment = ProcedurePayment.objects.create(
        procedure=procedure,
        amount=amount,
        status=ProcedurePayment.Status.PENDING,
    )

    procedure.reviewed_by = reviewer
    procedure.reviewed_at = evaluation.evaluated_at
    procedure.review_observation = observation
    procedure.status = Procedure.Status.PAYMENT_PENDING
    if result == ProcedureEvaluation.Result.UNSUBSANABLE:
        procedure.rejection_reason = observation
    procedure.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_observation", "rejection_reason"])
    return evaluation, opinion, payment
