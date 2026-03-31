import csv
import json
import random
import time
from pathlib import Path
from typing import List

import typer
from google import genai
from google.cloud import storage
from google.genai.types import JobState

app = typer.Typer(help="Simulated police report generator")

def create_batch_request(claim_id: int, claim_data: dict, chosen_template_content: str) -> dict:
    request_id = f"claim_{claim_id}_{time.time_ns()}"

    prompt_text = f"Please generate a police report for the following claim data:\n{json.dumps(claim_data, indent=2)}"

    system_instruction_text = (
        "You are an expert insurance claims adjuster. Your task is to generate a markdown "
        "police report based on the provided claim data, using the following template. "
        "Fill out all relevant sections of the template completely.\n\n"
        f"--- REPORT TEMPLATE ---\n"
        f"{chosen_template_content}\n"
        "--- END OF TEMPLATE ---"
    )

    return {
        "request_id": request_id, 
        "request": {
            "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
            "systemInstruction": {
                "parts": [{"text": system_instruction_text}]
            }
        }
    }        

@app.command()
def generate_reports(
    input_csv: Path=typer.Option(
        ..., "--input", "-i", help="Path to the input CSV file", exists=True, dir_okay=False
    ),
    output_dir: Path=typer.Option(
        ..., "--output", "-o", help="Path to the output directory that will receive generated reports.", file_okay=False
    ),
    template_files: List[Path]=typer.Option(
        ..., "--template", "-t", help="One or more markdown template files to use for report generation.", exists=True, dir_okay=False
    ),
    gcs_bucket: str=typer.Option(
        ..., "--gcs-bucket", "-b", help="Google Cloud Storage bucket name for batch input/output."
    ),
    project: str = typer.Option(
        ..., "--project", "-p", envvar="GOOGLE_CLOUD_PROJECT", help="Google Cloud Project ID."
    ),
    location: str=typer.Option(
        "us-central1", "--location", "-l", envvar="GOOGLE_CLOUD_LOCATION", help="Google Cloud region."
    )   
):
    # Step 1. Preparation
    typer.echo(f"Ensuring output directory '{output_dir}' exists...")
    output_dir.mkdir(parents=True, exist_ok=True)

    # Read ALL template files into a list of strings
    typer.echo(f"Reading markdown template(s) from '{[str(f) for f in template_files]}'...")
    all_templates_content = [tf.read_text(encoding="utf-8") for tf in template_files]

    if not all_templates_content:
        typer.echo("Error: No template files provided. Cannot generate reports.", err=True)
        raise typer.Exit(code=1)

    # Step 2. Filter CSV and Build the Local JSONL File
    typer.echo(f"Reading claims from {input_csv} and filtering...")

    # Use a temporary file for batch requests. It will be uploaded to GCS.
    batch_input_jsonl_path = output_dir / f"batch_requests_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"
    processed_claims_count = 0

    try:
        with open(input_csv, mode='r', encoding='utf-8') as csvfile, \
            open(batch_input_jsonl_path, mode='w', encoding='utf-8') as jsonlfile:

            reader = csv.DictReader(csvfile)
            police_report_column = "police_report_available"

            if police_report_column not in reader.fieldnames:
                typer.echo(
                    "Error: CSV is missing the '{police_report_column}' column. "
                    "Please check your CSV or specify the correct column name.",
                    err=True
                )
                raise typer.Exit(code=1)
            
            current_row_number = 0

            for row in reader:
                current_row_number += 1

                # Check if police report was filed
                if row.get(police_report_column) == "YES":
                    chosen_template = random.choice(all_templates_content)
                    batch_request_line = create_batch_request(current_row_number, row, chosen_template)
                    jsonlfile.write(json.dumps(batch_request_line) + '\n')
                    processed_claims_count += 1

            if processed_claims_count == 0:
                typer.echo("No claims found that match the filter criteria (police report filed). Exiting.", err=True)
                batch_input_jsonl_path.unlink(missing_ok=True) # Clean up empty file
                raise typer.Exit(code=0)
        
            typer.echo(f"Prepared {processed_claims_count} requests in local file: {batch_input_jsonl_path}")            

    except Exception as e:
        typer.echo(f"An error occurred during CSV processing: {e}", err=True)
        raise typer.Exit(code=1)
    
    # Step 3. Upload to Google Cloud Storage
    typer.echo(f"Uploading {batch_input_jsonl_path.name} to GCS bucket: {gcs_bucket}...")

    try:
        storage_client = storage.Client(project=project)
        bucket = storage_client.bucket(gcs_bucket)

        gcs_blob_name = f"input/{batch_input_jsonl_path.name}"
        blob = bucket.blob(gcs_blob_name)

        blob.upload_from_filename(str(batch_input_jsonl_path))

        gcs_input_uri = f"gs://{gcs_bucket}/{gcs_blob_name}"
        typer.echo(f"Successfully uploaded to {gcs_input_uri}")

    except Exception as e:
        typer.echo(f"Failed to upload file to Google Cloud Storage: {e}", err=True)
        raise typer.Exit(code=1)
    
    # Step 4. Submit the Batch Job to Vertex AI
    typer.echo("Submitting batch job to Vertex AI...")

    try:
        genai_client = genai.Client(vertexai=True, project=project, location=location)

        gcs_output_uri = f"gs://{gcs_bucket}/output/" 

        batch_job = genai_client.batches.create(
            model="gemini-2.5-flash",  # Or your chosen Gemini model for Vertex AI
            src=gcs_input_uri,
            config={
                "dest": gcs_output_uri,
                "display_name": f"police-report-batch-{time.strftime('%Y%m%d-%H%M%S')}"
            }
        )

        typer.echo(f"Batch job created. ID: {batch_job.name}")
        typer.echo(f"Initial State: {batch_job.state.name}") 

    except Exception as e:
        typer.echo(f"Failed to submit batch job to Vertex AI: {e}", err=True)
        raise typer.Exit(code=1)
    
    # Step 5: Monitor the Job and Process Results
    typer.echo("Monitoring job status. This may take a while...")

    try:
        completed_states = {
            JobState.JOB_STATE_SUCCEEDED,
            JobState.JOB_STATE_FAILED,
            JobState.JOB_STATE_CANCELLED,
            JobState.JOB_STATE_PAUSED,
            JobState.JOB_STATE_EXPIRED
        }

        while batch_job.state not in completed_states:
            time.sleep(30) # Poll every 30 seconds
            batch_job = genai_client.batches.get(name=batch_job.name)
            typer.echo(f"Current State: {batch_job.state}")

        if batch_job.state != JobState.JOB_STATE_SUCCEEDED:
            typer.echo(f"Batch job ended in a non-success state: {batch_job.state}", err=True)
            if hasattr(batch_job, 'error') and batch_job.error:
                typer.echo(f"Error details: {batch_job.error}", err=True)
            raise typer.Exit(code=1)
        
        typer.echo("Batch job SUCCEEDED!")

    except Exception as e:
        typer.echo(f"An error occurred while monitoring the batch job: {e}", err=True)
        raise typer.Exit(code=1)   

    # Step 6: Download and Process Results
    typer.echo("Downloading and processing results from GCS...")

    try:
        storage_client = storage.Client(project=project)
        bucket = storage_client.bucket(gcs_bucket)

        base_output_prefix = "output/"

        typer.echo(f"Searching for result files in bucket '{gcs_bucket}' under prefix '{base_output_prefix}'...")
        blobs = bucket.list_blobs(prefix=base_output_prefix)

        job_start_time = batch_job.create_time 
        result_blobs = [
            b for b in blobs 
            if b.name.endswith(".jsonl") and (b.time_created is None or b.time_created > job_start_time)
        ]

        if not result_blobs:
            typer.echo(f"Warning: Could not find any new .jsonl result files under gs://{gcs_bucket}/{base_output_prefix}. Please check the GCS bucket directly.", err=True)
            raise typer.Exit(code=1)

        saved_reports_count = 0
        for blob in result_blobs:
            typer.echo(f"Processing result file: {blob.name}")
            content = blob.download_as_text()

            for line in content.splitlines():
                if not line.strip():
                    continue
                try:
                    result_data = json.loads(line)

                    if "error" in result_data:
                        req_id = result_data.get('request', {}).get('request_id', 'unknown')
                        typer.echo(f"Model error for request {req_id}: {result_data['error']}", err=True)
                        continue
                    
                    request_id = result_data.get("request_id", f"unknown_req_{time.time_ns()}")

                    markdown_text = (
                        result_data.get("response", {})
                        .get("candidates", [{}])[0]
                        .get("content", {})
                        .get("parts", [{}])[0]
                        .get("text", "")
                    )

                    if markdown_text:
                        output_filepath = output_dir / f"{request_id}.md"
                        output_filepath.write_text(markdown_text, encoding="utf-8")
                        saved_reports_count += 1
                    else:
                        typer.echo(f"Warning: No text generated for request {request_id}", err=True)  

                except json.JSONDecodeError:
                    typer.echo(f"Error decoding JSON line from GCS output: {line[:50]}...", err=True)
                except Exception as e:
                    typer.echo(f"Error processing a result row from GCS output: {e}", err=True)

        if saved_reports_count == 0:
            typer.echo(f"No valid reports were generated or saved from {actual_output_uri}.")
        else:
            typer.echo(f"Successfully saved {saved_reports_count} police reports to '{output_dir}'.")

    except Exception as e:
        typer.echo(f"An error occurred while downloading or processing results: {e}", err=True)
        raise typer.Exit(code=1)

if __name__ == "__main__":
    app()
