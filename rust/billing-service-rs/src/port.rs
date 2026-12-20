//! The Rust port of `src/meshpipeline/application/billing_service.py` (`unsubscribed`). The rest
//! reads ORM rows or calls Stripe and stays with its callers.

#![forbid(unsafe_code)]

/// Port of `unsubscribed` (`src/meshpipeline/application/billing_service.py:194`): the stated answer
/// for an organisation with no plan.
pub fn unsubscribed() -> Result<serde_json::Value, String> {
    Ok(serde_json::json!({
        "plan": "",
        "status": "",
        "current_period_end": null,
        "included_credits": 0,
        "has_billing_account": false,
    }))
}

#[cfg(test)]
mod tests {
    #[test]
    fn the_unsubscribed_answer() {
        let v = super::unsubscribed().unwrap();
        assert_eq!(v["included_credits"], 0);
        assert_eq!(v["has_billing_account"], false);
        assert!(v["current_period_end"].is_null());
    }
}
