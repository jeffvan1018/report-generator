## Description
Use this script to iterate through an input CSV file and generate artificial police reports using the supplied data.

## Expected input format
The CSV file should include:
- months_as_customer
- age
- policy_number
- policy_bind_date
- policy_state
- policy_csl
- policy_deductable
- policy_annual_premium
- umbrella_limit
- insured_zip
- insured_sex
- insured_education_level
- insured_occupation
- insured_hobbies
- insured_relationship
- capital-gains
- capital-loss
- incident_date
- incident_type
- collision_type
- incident_severity
- authorities_contacted
- incident_state
- incident_city
- incident_location
- incident_hour_of_the_day
- number_of_vehicles_involved
- property_damage
- bodily_injuries
- witnesses
- police_report_available
- total_claim_amount
- injury_claim
- property_claim
- vehicle_claim
- auto_make
- auto_model
- auto_year
- fraud_reported

## Prerequisites
1. Google Cloud Project
```
gcloud projects create YOUR_PROJECT_ID
gcloud billing projects link YOUR_PROJECT_ID \
  --billing-account=YOUR_BILLING_ACCOUNT_ID
```

2. Vertex AI API
```
gcloud services enable --project=YOUR_PROJECT_ID \
  aiplatform.googleapis.com
```

3. Google Cloud Storage Bucket 
```
gcloud storage buckets create gs://YOUR_BUCKET_NAME \
  --project=YOUR_PROJECT_ID
  --location=us-central1
```

## Usage
```
uv run --env-file .env main.py \
  -i ./sample_insurance_claims.csv \
  -o ./output \
  -t template-01.md \
  -b police-report-bucket
```