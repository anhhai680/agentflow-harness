namespace Acme.Billing.Api;

/// <summary>One bill, sent.</summary>
public class Invoice
{
    public Invoice(Biller issuedBy)
    {
        IssuedBy = issuedBy;
    }

    public Biller IssuedBy { get; }
}
